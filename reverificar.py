#!/usr/bin/env python3
"""
Reverificação de páginas e links que a coleta principal deixou em dúvida.

Uso (dentro de ~/tcc-nits, com o venv ativado):

  # 1) código HTTP de cada página da lista (rápido, cerca de 5 minutos)
  python reverificar.py paginas --input urls_completo.csv --out resultados

  # 2) nova checagem dos links marcados como quebrados (pode levar de 30 a 60 minutos)
  python reverificar.py links --out resultados

Por que existe:
  - a coleta principal não guarda o código HTTP da página; uma página que
    devolve 401, 404 ou 5xx pode ter sido medida como se fosse um portal normal;
  - na checagem de links, erro de certificado, timeout e bloqueio de robô
    eram contados como "link quebrado". Aqui cada link ganha uma categoria
    própria, testada sem validar o certificado e com prazo maior.

Saídas:
  resultados/status_paginas.csv       url, status_http, url_final, tipo_conteudo, erro
  resultados/links_reverificados.csv  link, status_novo, erro_novo, categoria
"""
import argparse
import csv
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0.0.0 Safari/537.36 AvaliacaoNITs-TCC/1.0")


def pedir(url: str, timeout) -> requests.Response:
    """HEAD e, se falhar ou for recusado, GET. Certificado não é validado,
    porque aqui interessa se o endereço responde, não se o certificado é bom."""
    h = {"User-Agent": UA}
    try:
        r = requests.head(url, headers=h, timeout=timeout, allow_redirects=True, verify=False)
        if r.status_code < 400:
            return r
    except requests.RequestException:
        pass
    return requests.get(url, headers=h, timeout=timeout, allow_redirects=True,
                        verify=False, stream=True)


def status_pagina(url: str) -> dict:
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=(15, 40),
                         allow_redirects=True, verify=False, stream=True)
        res = {"url": url, "status_http": r.status_code, "url_final": r.url,
               "tipo_conteudo": r.headers.get("content-type", "").split(";")[0], "erro": ""}
        r.close()
        return res
    except requests.RequestException as e:
        return {"url": url, "status_http": "", "url_final": "", "tipo_conteudo": "",
                "erro": type(e).__name__}


def categoria(status, erro) -> str:
    if status == "" or pd.isna(status):
        return "sem resposta"
    s = int(status)
    if s < 400:
        return "funciona"
    if s in (404, 410):
        return "inexistente (404/410)"
    if s >= 500 and s != 999:
        return "erro do servidor (5xx)"
    if s in (401, 403, 429, 999):
        return "bloqueio ou acesso restrito"
    return "outro erro 4xx"


def status_link(link: str) -> dict:
    try:
        r = pedir(link, timeout=(10, 25))
        res = {"link": link, "status_novo": r.status_code, "erro_novo": ""}
        r.close()
    except requests.RequestException as e:
        res = {"link": link, "status_novo": "", "erro_novo": type(e).__name__}
    res["categoria"] = categoria(res["status_novo"], res["erro_novo"])
    return res


def executar(itens, fn, trabalhadores, saida: Path, campos):
    feitos = 0
    with ThreadPoolExecutor(max_workers=trabalhadores) as ex, \
            saida.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for r in ex.map(fn, itens):
            w.writerow(r)
            feitos += 1
            if feitos % 50 == 0:
                print(f"  {feitos}/{len(itens)}", flush=True)
    print(f"Gravado em {saida}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("modo", choices=["paginas", "links"])
    ap.add_argument("--input", default="urls_completo.csv")
    ap.add_argument("--out", default="resultados")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    if a.modo == "paginas":
        urls = pd.read_csv(a.input, dtype=str, keep_default_na=False).url.drop_duplicates().tolist()
        print(f"Testando {len(urls)} páginas...")
        executar(urls, status_pagina, 6, out / "status_paginas.csv",
                 ["url", "status_http", "url_final", "tipo_conteudo", "erro"])
        d = pd.read_csv(out / "status_paginas.csv", dtype=str, keep_default_na=False)
        ruins = d[~d.status_http.isin([str(x) for x in range(200, 400)])]
        print(f"\n{len(ruins)} páginas sem resposta 2xx/3xx:")
        print(ruins[["url", "status_http", "erro"]].to_string(index=False))
    else:
        arq = out / "analise" / "tabela_links_quebrados.csv"
        if not arq.exists():
            sys.exit(f"Rode antes 'python analise.py {out}' para gerar {arq}")
        links = pd.read_csv(arq).link.drop_duplicates().tolist()
        dest = out / "links_reverificados.csv"
        antigos = pd.read_csv(dest, keep_default_na=False) if dest.exists() else None
        if antigos is not None:  # retoma: só testa o que ainda não foi reverificado
            links = [l for l in links if l not in set(antigos.link)]
        print(f"Testando {len(links)} links únicos" + (" (os demais já estavam reverificados)" if antigos is not None else "") + "...")
        if links:
            tmp = out / "links_reverificados_novos.csv"
            executar(links, status_link, 6, tmp, ["link", "status_novo", "erro_novo", "categoria"])
            novos = pd.read_csv(tmp, keep_default_na=False)
            tmp.unlink()
            d = pd.concat([antigos, novos]) if antigos is not None else novos
            d.to_csv(dest, index=False, encoding="utf-8-sig")
        d = pd.read_csv(dest)
        print("\n" + d.categoria.value_counts().to_string())


if __name__ == "__main__":
    main()