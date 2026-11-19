#!/usr/bin/env python3
"""
Pipeline de avaliação automatizada dos portais dos NITs.

Uso (dentro da pasta ~/tcc-nits, com o venv ativado):

  python pipeline.py discover --input urls.csv --out-csv urls_completo.csv
  python pipeline.py run --input urls_completo.csv --out resultados --limit 5
  python pipeline.py consolidate --out resultados --input urls_completo.csv

O comando "discover" abre a página inicial de cada NIT e escolhe sozinho, pelos
links do menu, as páginas de propriedade intelectual, vitrine, normas e contato.
Revise o urls_completo.csv antes de rodar a coleta.

O CSV de entrada precisa das colunas:
  universidade, regiao, porte, tipo_pagina, url
O tipo_pagina "inicial" recebe várias execuções do Lighthouse (--lh-repeats);
as demais páginas recebem uma execução.

O script retoma de onde parou: arquivos já gerados em <out>/raw são pulados.
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import socket
import ssl
import statistics
import subprocess
import traceback
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

import pandas as pd
import requests
import urllib3
from playwright.sync_api import sync_playwright

# O teste http->https usa verify=False de propósito; o aviso só polui a saída.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE = Path(__file__).resolve().parent
AXE_JS = BASE / "node_modules" / "axe-core" / "axe.min.js"
LH_BIN = BASE / "node_modules" / ".bin" / "lighthouse"

AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
SEC_HEADERS = [
    "strict-transport-security",
    "content-security-policy",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
]
# User-Agent de navegador comum, com um sufixo que identifica a pesquisa. Um UA fora do
# padrão faz alguns portais derrubarem a conexão.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0.0.0 Safari/537.36 AvaliacaoNITs-TCC/1.0")
MAX_LINKS = 60


# ---------------------------------------------------------------- utilitários
def abrir_pagina(page, url: str, espera_ms: int = 2000) -> None:
    """Abre a página sem depender do evento 'load', que alguns portais lentos nunca disparam.

    Espera o HTML (domcontentloaded, até 60 s) e depois dá uma chance extra ao carregamento
    completo (até 15 s); se não terminar, segue com o que já carregou.
    """
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("load", timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(espera_ms)


def precisa_refazer(f: Path, refazer_erros: bool) -> bool:
    """True se o resultado ainda não existe (ou, com --refazer-erros, se terminou em erro)."""
    if not f.exists():
        return True
    if refazer_erros:
        try:
            return "erro" in json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return True
    return False


def h(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def agora() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def salvar(path: Path, dados: dict) -> None:
    path.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")


def ler_entrada(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        linhas = list(csv.DictReader(f))
    obrig = {"universidade", "regiao", "porte", "tipo_pagina", "url"}
    faltam = obrig - set(linhas[0].keys()) if linhas else obrig
    if faltam:
        sys.exit(f"Colunas ausentes no CSV: {sorted(faltam)}")
    return [l for l in linhas if l["url"].strip()]


def criterios_wcag(tags: list[str]) -> list[str]:
    """Converte tags do axe (ex.: wcag143) em critérios (1.4.3)."""
    out = []
    for t in tags:
        m = re.fullmatch(r"wcag(\d)(\d)(\d+)", t)
        if m:
            out.append(f"{m.group(1)}.{m.group(2)}.{m.group(3)}")
    return out


def nivel_wcag(tags: list[str]) -> str:
    if any(t in ("wcag2aa", "wcag21aa", "wcag22aa") for t in tags):
        return "AA"
    if any(t in ("wcag2a", "wcag21a") for t in tags):
        return "A"
    return ""


# ----------------------------------------------------------------- segurança
def certificado(host: str) -> dict:
    res = {"cert_valido": False, "cert_expira_em": None, "cert_erro": None}
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=10) as s:
            with ctx.wrap_socket(s, server_hostname=host) as ss:
                cert = ss.getpeercert()
        exp = dt.datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z")
        res["cert_valido"] = True
        res["cert_expira_em"] = exp.date().isoformat()
    except Exception as e:  # certificado inválido, porta fechada etc.
        res["cert_erro"] = f"{type(e).__name__}: {e}"[:200]
    return res


def checar_seguranca(url: str) -> dict:
    p = urlparse(url)
    res = {"url_final": None, "https_final": False, "http_redireciona_https": None}
    res.update(certificado(p.hostname))
    try:
        r = requests.get(url, timeout=20, headers={"User-Agent": UA},
                         verify=res["cert_valido"])
        res["url_final"] = r.url
        res["https_final"] = r.url.lower().startswith("https://")
        hdr = {k.lower(): v for k, v in r.headers.items()}
        for k in SEC_HEADERS:
            res[f"hdr_{k.replace('-', '_')}"] = k in hdr
    except Exception as e:
        res["erro_requisicao"] = f"{type(e).__name__}: {e}"[:200]
    try:
        http_url = "http://" + p.hostname + (p.path or "/")
        r = requests.get(http_url, timeout=15, headers={"User-Agent": UA},
                         verify=False, allow_redirects=True)
        res["http_redireciona_https"] = r.url.lower().startswith("https://")
    except Exception:
        res["http_redireciona_https"] = None
    return res


# --------------------------------------------------------------------- links
def checar_um_link(link: str) -> dict:
    try:
        r = requests.head(link, timeout=10, allow_redirects=True,
                          headers={"User-Agent": UA})
        if r.status_code >= 400 or r.status_code == 405:
            r = requests.get(link, timeout=10, allow_redirects=True, stream=True,
                             headers={"User-Agent": UA})
        return {"link": link, "status": r.status_code, "quebrado": r.status_code >= 400}
    except Exception as e:
        return {"link": link, "status": None, "quebrado": True,
                "erro": type(e).__name__}


def checar_links(hrefs: list[str]) -> dict:
    vistos, links = set(), []
    for href in hrefs:
        if not isinstance(href, str):
            continue
        try:
            href = urldefrag(href)[0]
        except (ValueError, TypeError):
            continue
        if href.startswith(("http://", "https://")) and href not in vistos:
            vistos.add(href)
            links.append(href)
    total = len(links)
    links = links[:MAX_LINKS]
    with ThreadPoolExecutor(max_workers=8) as ex:
        resultados = list(ex.map(checar_um_link, links))
    quebrados = [r for r in resultados if r["quebrado"]]
    return {"links_unicos": total, "links_testados": len(links),
            "links_quebrados": len(quebrados), "detalhe_quebrados": quebrados}


# ---------------------------------------------------------- axe + seguranca
def medir_base(browser, url: str) -> dict:
    reg = {"url": url, "coletado_em": agora(), "tempos_s": {}}

    t = time.perf_counter()
    reg["seguranca"] = checar_seguranca(url)
    reg["tempos_s"]["seguranca"] = round(time.perf_counter() - t, 2)

    ctx = browser.new_context(viewport={"width": 1366, "height": 768},
                              ignore_https_errors=True, user_agent=UA)
    page = ctx.new_page()
    try:
        t = time.perf_counter()
        abrir_pagina(page, url, 1500)
        reg["tempos_s"]["carregamento"] = round(time.perf_counter() - t, 2)

        t = time.perf_counter()
        page.add_script_tag(path=str(AXE_JS))
        res = page.evaluate(
            "opts => axe.run(document, opts)",
            {"runOnly": {"type": "tag", "values": AXE_TAGS}},
        )
        reg["tempos_s"]["axe"] = round(time.perf_counter() - t, 2)
        reg["axe_versao"] = res.get("testEngine", {}).get("version")
        reg["axe_violacoes"] = [
            {
                "regra": v["id"],
                "impacto": v.get("impact"),
                "criterios_wcag": criterios_wcag(v["tags"]),
                "nivel": nivel_wcag(v["tags"]),
                "descricao": v.get("help"),
                "elementos": len(v["nodes"]),
            }
            for v in res["violations"]
        ]
        reg["axe_incompletos"] = len(res.get("incomplete", []))
        reg["axe_regras_aprovadas"] = len(res.get("passes", []))

        hrefs = page.eval_on_selector_all("a[href]", "els => els.map(a => a.href)")
        t = time.perf_counter()
        reg["links"] = checar_links(hrefs)
        reg["tempos_s"]["links"] = round(time.perf_counter() - t, 2)
    except Exception as e:
        # guarda também o ponto do código onde falhou, para diagnóstico
        tb = traceback.extract_tb(e.__traceback__)[-1]
        reg["erro"] = (f"{type(e).__name__}: {e} [{Path(tb.filename).name}:{tb.lineno} {tb.name}]")[:300]
    finally:
        ctx.close()
    reg["tempos_s"]["total_base"] = round(sum(reg["tempos_s"].values()), 2)
    return reg


# ----------------------------------------------------------------- lighthouse
def uma_execucao_lighthouse(url: str, modo: str, chrome: str, tmp: Path) -> dict:
    saida = tmp / f"lh_{h(url)}_{modo}.json"
    cmd = [
        str(LH_BIN), url, "--output=json", f"--output-path={saida}", "--quiet",
        "--only-categories=performance,accessibility,best-practices,seo",
        "--chrome-flags=--headless=new --no-sandbox --ignore-certificate-errors",
    ]
    if modo == "desktop":
        cmd.append("--preset=desktop")
    env = dict(os.environ, CHROME_PATH=chrome)
    t = time.perf_counter()
    try:
        subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=150,
                       check=True)
    except subprocess.CalledProcessError as e:
        return {"erro": (e.stderr or "")[-300:], "tempo_s": round(time.perf_counter() - t, 2)}
    except subprocess.TimeoutExpired:
        return {"erro": "timeout 150s", "tempo_s": 150.0}
    dur = round(time.perf_counter() - t, 2)
    j = json.loads(saida.read_text(encoding="utf-8"))
    saida.unlink(missing_ok=True)
    cat = j["categories"]
    aud = j["audits"]

    def nota(k):
        s = cat.get(k, {}).get("score")
        return None if s is None else round(s * 100)

    return {
        "performance": nota("performance"),
        "acessibilidade": nota("accessibility"),
        "boas_praticas": nota("best-practices"),
        "seo": nota("seo"),
        "lcp_ms": aud["largest-contentful-paint"].get("numericValue"),
        "cls": aud["cumulative-layout-shift"].get("numericValue"),
        "tbt_ms": aud["total-blocking-time"].get("numericValue"),
        "versao": j.get("lighthouseVersion"),
        "tempo_s": dur,
    }


def medir_lighthouse(url: str, modo: str, repeticoes: int, chrome: str, tmp: Path) -> dict:
    execs = []
    for _ in range(repeticoes):
        execs.append(uma_execucao_lighthouse(url, modo, chrome, tmp))
        if "erro" in execs[-1]:  # se falhou, não gasta tempo repetindo
            break
    ok = [e for e in execs if "erro" not in e]
    reg = {"url": url, "modo": modo, "coletado_em": agora(),
           "execucoes": execs, "execucoes_ok": len(ok),
           "tempo_total_s": round(sum(e["tempo_s"] for e in execs), 2)}
    if ok:
        for k in ("performance", "acessibilidade", "boas_praticas", "seo",
                  "lcp_ms", "cls", "tbt_ms"):
            vals = [e[k] for e in ok if e.get(k) is not None]
            reg[k] = statistics.median(vals) if vals else None
    else:
        reg["erro"] = execs[-1].get("erro")
    return reg


# ------------------------------------------------------------------- comando run
def cmd_run(a):
    if not AXE_JS.exists() or not LH_BIN.exists():
        sys.exit("axe-core ou lighthouse não encontrados. Rode 'npm install lighthouse axe-core' "
                 "na pasta do script.")
    linhas = ler_entrada(a.input)
    if a.limit:
        linhas = linhas[: a.limit]
    raw = Path(a.out) / "raw"
    tmp = Path(a.out) / "tmp"
    raw.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        chrome = p.chromium.executable_path
        browser = p.chromium.launch(headless=True)
        for i, l in enumerate(linhas, 1):
            url, tipo = l["url"].strip(), l["tipo_pagina"].strip().lower()
            print(f"[{i}/{len(linhas)}] {l['universidade']} | {tipo} | {url}", flush=True)
            f_base = raw / f"{h(url)}_base.json"
            if precisa_refazer(f_base, a.refazer_erros):
                reg = medir_base(browser, url)
                reg.update({k: l[k] for k in ("universidade", "regiao", "porte", "tipo_pagina")})
                salvar(f_base, reg)
                print(f"    base: {reg['tempos_s'].get('total_base')} s"
                      + (f"  ERRO {reg['erro']}" if "erro" in reg else ""), flush=True)
            if a.so_base:
                continue
            for modo in ("desktop", "mobile"):
                f_lh = raw / f"{h(url)}_lh_{modo}.json"
                if not precisa_refazer(f_lh, a.refazer_erros):
                    continue
                rep = a.lh_repeats if tipo == "inicial" else 1
                reg = medir_lighthouse(url, modo, rep, chrome, tmp)
                reg.update({k: l[k] for k in ("universidade", "regiao", "porte", "tipo_pagina")})
                salvar(f_lh, reg)
                print(f"    lighthouse {modo} x{rep}: {reg['tempo_total_s']} s"
                      + (f"  ERRO {reg['erro']}" if "erro" in reg else ""), flush=True)
        browser.close()
    print("Coleta concluída. Rode: python pipeline.py consolidate --out", a.out)


# ------------------------------------------------------------ comando consolidate
def cmd_consolidate(a):
    raw = Path(a.out) / "raw"
    bases = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(raw.glob("*_base.json"))]
    lhs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(raw.glob("*_lh_*.json"))]
    if a.input:  # só URLs que ainda estão na lista (ignora as removidas ou trocadas)
        na_lista = {l["url"] for l in ler_entrada(a.input)}
        bases = [b for b in bases if b["url"] in na_lista]
        lhs = [x for x in lhs if x["url"] in na_lista]
    if not bases:
        sys.exit("Nenhum resultado em " + str(raw))

    paginas, viol = [], []
    lh_idx = {(x["url"], x["modo"]): x for x in lhs}
    for b in bases:
        s = b.get("seguranca", {})
        linha = {
            "universidade": b.get("universidade"), "regiao": b.get("regiao"),
            "porte": b.get("porte"), "tipo_pagina": b.get("tipo_pagina"),
            "url": b["url"], "coletado_em": b["coletado_em"], "erro_base": b.get("erro"),
            "violacoes_axe": len(b.get("axe_violacoes", [])) if "axe_violacoes" in b else None,
            "elementos_afetados": sum(v["elementos"] for v in b.get("axe_violacoes", [])),
            "criticas": sum(v["impacto"] == "critical" for v in b.get("axe_violacoes", [])),
            "serias": sum(v["impacto"] == "serious" for v in b.get("axe_violacoes", [])),
            "moderadas": sum(v["impacto"] == "moderate" for v in b.get("axe_violacoes", [])),
            "leves": sum(v["impacto"] == "minor" for v in b.get("axe_violacoes", [])),
            "https_final": s.get("https_final"), "cert_valido": s.get("cert_valido"),
            "http_redireciona_https": s.get("http_redireciona_https"),
            "cabecalhos_seguranca": sum(bool(s.get(f"hdr_{k.replace('-', '_')}")) for k in SEC_HEADERS),
            "links_testados": b.get("links", {}).get("links_testados"),
            "links_quebrados": b.get("links", {}).get("links_quebrados"),
        }
        for modo in ("desktop", "mobile"):
            x = lh_idx.get((b["url"], modo), {})
            for k in ("performance", "acessibilidade", "boas_praticas", "seo",
                      "lcp_ms", "cls", "tbt_ms"):
                linha[f"{k}_{modo}"] = x.get(k)
        paginas.append(linha)
        for v in b.get("axe_violacoes", []):
            viol.append({"universidade": b.get("universidade"), "regiao": b.get("regiao"),
                         "url": b["url"], "regra": v["regra"], "impacto": v["impacto"],
                         "criterios_wcag": ";".join(v["criterios_wcag"]), "nivel": v["nivel"],
                         "elementos": v["elementos"], "descricao": v["descricao"]})

    out = Path(a.out)
    pd.DataFrame(paginas).to_csv(out / "paginas.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(viol).to_csv(out / "violacoes.csv", index=False, encoding="utf-8-sig")
    print(f"paginas.csv ({len(paginas)} páginas) e violacoes.csv ({len(viol)} linhas) gerados em {out}/")

    # ---- tempos e projeção
    t_base = [b["tempos_s"]["total_base"] for b in bases if "total_base" in b["tempos_s"]]
    t_lh = [x["tempo_total_s"] for x in lhs]
    por_etapa = {}
    for b in bases:
        for k, v in b["tempos_s"].items():
            if k != "total_base":
                por_etapa.setdefault(k, []).append(v)
    print("\nTempo médio por página (segundos):")
    for k, v in por_etapa.items():
        print(f"  {k:<14} {statistics.mean(v):7.1f}  (n={len(v)})")
    if t_lh:
        un = [e["tempo_s"] for x in lhs for e in x["execucoes"] if "erro" not in e]
        if un:
            print(f"  lighthouse (1 execução, média): {statistics.mean(un):.1f} s  (n={len(un)})")
    if a.input:
        n = len(ler_entrada(a.input))
        n_ini = sum(1 for l in ler_entrada(a.input) if l["tipo_pagina"].strip().lower() == "inicial")
        base = statistics.mean(t_base) if t_base else 0
        lh1 = statistics.mean(un) if t_lh and un else 0
        reps = a.lh_repeats
        total = n * base + 2 * lh1 * (n + n_ini * (reps - 1))
        print(f"\nProjeção para {n} páginas ({n_ini} iniciais, {reps} execuções Lighthouse nas iniciais):")
        print(f"  ~{total / 3600:.1f} horas (sequencial), desktop + mobile")
        print(f"  só axe/segurança/links, sem Lighthouse: ~{n * base / 3600:.1f} horas")


# ------------------------------------------------------------- comando discover
# Ordem importa: uma URL escolhida para uma categoria não é usada em outra.
CATEGORIAS = {
    "vitrine": ["vitrine", "portfolio", "tecnologias disponiveis", "oferta tecnologica",
                "ofertas tecnologicas", "tecnologias para licenciamento", "licenciamento"],
    "propriedade_intelectual": ["propriedade intelectual", "propriedade industrial", "patente",
                                "registro de software", "programa de computador",
                                "protecao do conhecimento", "como proteger", "protecao"],
    "contato": ["contato", "fale conosco", "fale com", "equipe", "onde estamos", "atendimento"],
    "normas": ["normas", "formulario", "formularios", "resolucao", "resolucoes",
               "politica de inovacao", "regimento", "legislacao", "documentos", "modelos"],
}
EXT_IGNORADAS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".zip", ".rar",
                 ".jpg", ".jpeg", ".png", ".gif", ".svg", ".mp4", ".mp3", ".odt", ".ods")
PENALIDADE_PATH = ("noticia", "noticias", "news", "blog", "evento", "eventos", "ultimas",
                   "edital", "editais")


def sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


def dominio_base(host: str) -> str:
    """Domínio registrável aproximado (ex.: nit.ufv.br -> ufv.br; x.ufmg.edu.br -> ufmg.edu.br)."""
    partes = (host or "").lower().split(".")
    if len(partes) >= 3 and partes[-2] in ("edu", "gov", "com", "org", "net") and partes[-1] == "br":
        return ".".join(partes[-3:])
    return ".".join(partes[-2:])


def pontuar(categoria: str, texto: str, url: str) -> int:
    t = sem_acento(texto).strip()
    path = sem_acento(urlparse(url).path)
    path_norm = re.sub(r"[-_/.]+", " ", path)
    if len(t) > 80:  # títulos longos costumam ser notícias, não itens de menu
        return 0
    pts = 0
    for kw in CATEGORIAS[categoria]:
        if kw in t:
            pts += 3 + (1 if t == kw else 0)
        if kw in path_norm:
            pts += 2
    if pts and any(p in path_norm.split() for p in PENALIDADE_PATH):
        pts -= 4
    return pts


def escolher_paginas(home: str, ancoras: list[dict], ignorar=()) -> dict:
    """Recebe os links da página inicial e devolve {categoria: {url, texto, pontos}}."""
    base = dominio_base(urlparse(home).hostname)
    home_norm = urldefrag(home)[0].rstrip("/")
    candidatos, vistos = [], set()
    for ordem, a in enumerate(ancoras):
        href = urldefrag(urljoin(home, a["href"]))[0]
        p = urlparse(href)
        if p.scheme not in ("http", "https"):
            continue
        if dominio_base(p.hostname) != base:
            continue
        if p.path.lower().endswith(EXT_IGNORADAS):
            continue
        if href.rstrip("/") == home_norm or href in vistos:
            continue
        vistos.add(href)
        candidatos.append({"url": href, "texto": " ".join((a.get("texto") or "").split()), "ordem": ordem})

    usados, escolhidas = set(), {}
    for cat in CATEGORIAS:
        if cat in ignorar:  # categoria já informada à mão no CSV
            continue
        melhor = None
        for c in candidatos:
            if c["url"] in usados:
                continue
            pts = pontuar(cat, c["texto"], c["url"])
            if pts < 2:
                continue
            profundidade = urlparse(c["url"]).path.strip("/").count("/")
            chave = (-pts, profundidade, c["ordem"])
            if melhor is None or chave < melhor[0]:
                melhor = (chave, c, pts)
        if melhor:
            _, c, pts = melhor
            usados.add(c["url"])
            escolhidas[cat] = {"url": c["url"], "texto": c["texto"], "pontos": pts}
    return escolhidas


def coletar_ancoras(browser, url: str) -> dict:
    ctx = browser.new_context(viewport={"width": 1366, "height": 768},
                              ignore_https_errors=True, user_agent=UA)
    page = ctx.new_page()
    try:
        abrir_pagina(page, url, 2000)
        ancoras = page.eval_on_selector_all(
            "a[href]",
            "els => els.map(a => ({href: a.href, texto: (a.innerText || a.title || a.getAttribute('aria-label') || '').trim()}))",
        )
        return {"url": url, "ancoras": ancoras, "url_final": page.url, "erro": None}
    except Exception as e:
        return {"url": url, "ancoras": [], "url_final": None, "erro": f"{type(e).__name__}: {e}"[:300]}
    finally:
        ctx.close()


def cmd_discover(a):
    linhas = ler_entrada(a.input)
    homes = [l for l in linhas if l["tipo_pagina"].strip().lower() == "inicial"]
    outros = [l for l in linhas if l["tipo_pagina"].strip().lower() != "inicial"]
    cache = Path(a.out_dir) / "descoberta"
    cache.mkdir(parents=True, exist_ok=True)

    manuais = {}
    for o in outros:
        manuais.setdefault(o["universidade"], set()).add(o["tipo_pagina"].strip().lower())

    saida, relatorio = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for i, l in enumerate(homes, 1):
            url = l["url"].strip()
            f = cache / f"{h(url)}.json"
            dados = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
            if dados is None or dados.get("erro"):  # refaz os que falharam antes
                print(f"[{i}/{len(homes)}] {l['universidade']} | {url}", flush=True)
                dados = coletar_ancoras(browser, url)
                salvar(f, dados)
            achadas = escolher_paginas(dados.get("url_final") or url, dados["ancoras"],
                                       manuais.get(l["universidade"], ()))
            base = {k: l[k] for k in ("universidade", "regiao", "porte")}
            saida.append({**base, "tipo_pagina": "inicial", "url": url,
                          "descoberta": "manual", "texto_link": ""})
            for cat, x in achadas.items():
                saida.append({**base, "tipo_pagina": cat, "url": x["url"],
                              "descoberta": "automatica", "texto_link": x["texto"]})
            relatorio.append({
                "universidade": l["universidade"], "url_inicial": url,
                "links_na_pagina": len(dados["ancoras"]),
                "categorias_achadas": ";".join(achadas),
                "categorias_faltando": ";".join(c for c in CATEGORIAS if c not in achadas),
                "erro": dados.get("erro") or "",
            })
            print(f"    {len(dados['ancoras'])} links; achou: {', '.join(achadas) or 'nenhuma'}"
                  + (f"  ERRO {dados['erro']}" if dados.get("erro") else ""), flush=True)
        browser.close()

    for l in outros:  # páginas já informadas à mão são mantidas
        saida.append({**{k: l[k] for k in ("universidade", "regiao", "porte", "tipo_pagina", "url")},
                      "descoberta": "manual", "texto_link": ""})
    cols = ["universidade", "regiao", "porte", "tipo_pagina", "url", "descoberta", "texto_link"]
    pd.DataFrame(saida, columns=cols).to_csv(a.out_csv, index=False, encoding="utf-8-sig")
    rel = Path(a.out_csv).with_name(Path(a.out_csv).stem + "_relatorio.csv")
    pd.DataFrame(relatorio).to_csv(rel, index=False, encoding="utf-8-sig")
    n_auto = sum(1 for s in saida if s["descoberta"] == "automatica")
    print(f"\n{len(homes)} portais, {n_auto} páginas descobertas. "
          f"Revise {a.out_csv} (coluna texto_link mostra o texto do link escolhido) e {rel}.")


# ------------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="executa a coleta")
    r.add_argument("--input", required=True)
    r.add_argument("--out", default="resultados")
    r.add_argument("--limit", type=int, default=0, help="processa só as N primeiras linhas")
    r.add_argument("--lh-repeats", type=int, default=3,
                   help="execuções do Lighthouse nas páginas 'inicial' (mediana)")
    r.add_argument("--so-base", action="store_true", help="pula o Lighthouse (só axe, segurança, links)")
    r.add_argument("--refazer-erros", action="store_true",
                   help="ao retomar, repete também as medições que terminaram em erro")
    r.set_defaults(fn=cmd_run)

    d = sub.add_parser("discover", help="descobre páginas de PI, vitrine, normas e contato")
    d.add_argument("--input", required=True, help="CSV só com as páginas iniciais (urls.csv)")
    d.add_argument("--out-csv", default="urls_completo.csv")
    d.add_argument("--out-dir", default="resultados", help="pasta onde ficam os links já lidos (retomada)")
    d.set_defaults(fn=cmd_discover)

    c = sub.add_parser("consolidate", help="gera CSVs e resumo de tempos")
    c.add_argument("--out", default="resultados")
    c.add_argument("--input", help="CSV completo: limita o resultado às URLs da lista e projeta o tempo total")
    c.add_argument("--lh-repeats", type=int, default=3)
    c.set_defaults(fn=cmd_consolidate)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()