#!/usr/bin/env python3
"""
Análise dos resultados da coleta (Capítulo 5 do TCC).

Uso (dentro de ~/tcc-nits, com o venv ativado):
  pip install matplotlib scipy        # só na primeira vez
  python analise.py resultados

Lê resultados/paginas.csv e resultados/violacoes.csv (gerados por
'pipeline.py consolidate') e grava em resultados/analise/:
  - resumo.txt                 números principais, para citar no texto
  - tabela_regras.csv          violações por regra do axe
  - tabela_criterios.csv       violações por critério de sucesso da WCAG
  - tabela_universidades.csv   médias por universidade (unidade de análise)
  - tabela_regioes.csv         médias por região, com teste de Kruskal-Wallis
  - tabela_tipos.csv           medianas por tipo de página
  - tabela_porte.csv           só se a coluna 'porte' estiver preenchida
  - fig_regras.png, fig_regioes.png, fig_lighthouse.png

Se existirem (gerados por reverificar.py), também são usados:
  - resultados/status_paginas.csv: página com 401, 404, 410, 5xx ou sem resposta E sem
    Lighthouse completo sai da análise (listada em paginas_excluidas.csv). Se o
    Lighthouse rodou nos dois modos, a página respondia bem na coleta (ele falha
    em respostas 4xx/5xx), então ela fica, mesmo que hoje esteja fora do ar;
  - resultados/links_reverificados.csv: separa link realmente quebrado de erro de
    certificado, timeout e bloqueio de robô.

Critérios:
  - páginas com erro na etapa base (erro_base preenchido) ficam de fora;
  - médias do Lighthouse usam só as páginas em que ele rodou;
  - comparações entre grupos usam a universidade como unidade (média das
    suas páginas), para que portais com mais páginas não pesem mais.
"""
import json
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from scipy import stats

COR = "#2f5d8a"      # uma única cor para magnitude
COR_2 = "#9aa5b1"    # segunda série (cinza), legível em impressão P&B
plt.rcParams.update({
    "font.family": "serif", "font.size": 10,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": "#e3e6ea", "grid.linewidth": 0.6,
    "axes.axisbelow": True,
})

LH_COLS = ["performance", "acessibilidade", "boas_praticas", "seo"]
NOMES_LH = {"performance": "Desempenho", "acessibilidade": "Acessibilidade",
            "boas_praticas": "Boas práticas", "seo": "SEO"}


def kruskal(df, col, grupo):
    grupos = [g[col].dropna().values for _, g in df.groupby(grupo) if g[col].notna().sum() > 0]
    if len(grupos) < 2:
        return None, None
    h, p = stats.kruskal(*grupos)
    return h, p


REDES = ("facebook.com", "instagram.com", "twitter.com", "x.com", "linkedin.com",
         "youtube.com", "youtu.be", "wa.me", "whatsapp.com", "t.me", "tiktok.com")


# Quebrado = erro do cliente confirmado na segunda verificação. Os erros 5xx, como os
# links sem resposta, podem ser indisponibilidade temporária e são relatados à parte.
CONFIRMADOS = ("inexistente (404/410)", "outro erro 4xx")
TEMPO_ESGOTADO = ("ReadTimeout", "ConnectTimeout")


def carregar_links(out, urls_ok):
    """Lê os links 'quebrados' de resultados/raw (só de páginas analisadas) e,
    se houver reverificação, acrescenta a categoria de cada link."""
    raw = out / "raw"
    if not raw.exists():
        return None
    reg = []
    for f in raw.glob("*_base.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        if "erro" in d or d["url"] not in urls_ok:
            continue
        for q in d.get("links", {}).get("detalhe_quebrados", []):
            dom = (urlparse(q["link"]).hostname or "").lower().removeprefix("www.")
            reg.append({"universidade": d.get("universidade"), "url_pagina": d["url"], "link": q["link"],
                        "dominio": dom, "status": q.get("status"), "erro": q.get("erro"),
                        "rede_social": any(dom == r or dom.endswith("." + r) for r in REDES)})
    df = pd.DataFrame(reg, columns=["universidade", "url_pagina", "link", "dominio", "status", "erro", "rede_social"])
    rev = out / "links_reverificados.csv"
    if rev.exists():
        df = df.merge(pd.read_csv(rev).drop_duplicates("link"), on="link", how="left")
        # "lento": esgotou os 10 s da primeira verificação e respondeu na segunda (até 25 s)
        lento = df.erro.isin(TEMPO_ESGOTADO) & (df.categoria == "funciona")
        df.loc[lento, "categoria"] = "lento"
    return df


def detalhar_links(df, usa_rev, say, saida):
    """Resume os links marcados como quebrados na coleta e, se houver
    reverificação, a categoria final de cada um."""
    if df is None:
        say("  (pasta raw ausente: detalhamento dos links não feito)")
        return
    if df.empty:
        return
    df.to_csv(saida / "tabela_links_quebrados.csv", index=False, encoding="utf-8-sig")
    say("  Links marcados como quebrados na coleta (detalhe):")
    say("    por erro registrado: " + ", ".join(f"{k} ({v})" for k, v in
                                               df.erro.fillna("com status HTTP").value_counts().items()))
    st = df.status.fillna(-1).astype(int)
    say(f"    em redes sociais {int(df.rede_social.sum())}; "
        f"404/410 {int(st.isin([404, 410]).sum())}; 5xx {int(((st >= 500) & (st != 999)).sum())}; "
        f"sem resposta {int(df.status.isna().sum())}")
    say("    domínios com mais ocorrências: " + ", ".join(f"{k} ({v})" for k, v in Counter(df.dominio).most_common(6)))
    if usa_rev:
        say("  Após reverificação (sem validar certificado, prazo maior):")
        for k, v in df.categoria.fillna("não reverificado").value_counts().items():
            say(f"    {k:<30} {v:>5}")
        conf = int(df.categoria.isin(CONFIRMADOS).sum())
        say(f"    confirmados como quebrados: {conf}")
        lento = df[df.categoria == "lento"]
        if len(lento):
            dom = lento.dominio.value_counts()
            say(f"    lentos: {len(lento)} links, {lento.url_pagina.nunique()} páginas, "
                f"{lento.universidade.nunique()} universidades, {len(dom)} domínios; "
                f"três domínios concentram {dom.head(3).sum() / len(lento) * 100:.1f}%: "
                + ", ".join(f"{k} ({v})" for k, v in dom.head(5).items()))
        ssl = df[(df.erro == "SSLError") & (df.categoria == "funciona")]
        say(f"    funcionam, mas falharam só por certificado inválido no destino: {len(ssl)} "
            f"({ssl.dominio.nunique()} domínios)")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    saida = out / "analise"
    saida.mkdir(exist_ok=True)

    pag = pd.read_csv(out / "paginas.csv")
    vio = pd.read_csv(out / "violacoes.csv")
    linhas = []

    def say(s=""):
        print(s)
        linhas.append(s)

    # arquivos para download (PDF etc.) não são páginas: saem da lista
    baixar = pag.erro_base.fillna("").str.contains("Download is starting")
    if baixar.any():
        say(f"Fora da lista por serem arquivos para download, não páginas HTML: {int(baixar.sum())}")
    pag = pag[~baixar]
    ok = pag[pag.erro_base.isna()].copy()

    st_arq = out / "status_paginas.csv"
    if st_arq.exists():
        st = pd.read_csv(st_arq, dtype=str, keep_default_na=False)
        cod = pd.to_numeric(st.status_http, errors="coerce")
        st["excluir"] = cod.isna() | cod.isin([401, 404, 410]) | (cod >= 500)
        st["indeterminada"] = cod.isin([403, 429])
        ruins = ok.merge(st[["url", "status_http", "erro", "excluir", "indeterminada"]].rename(columns={"erro": "erro_status"}), on="url", how="left")
        sem_lh = ruins.performance_desktop.isna() | ruins.performance_mobile.isna()
        fora = ruins[(ruins.excluir == True) & sem_lh]  # noqa: E712
        instavel = ruins[(ruins.excluir == True) & ~sem_lh]  # noqa: E712
        fora[["universidade", "tipo_pagina", "url", "status_http", "erro_status"]].to_csv(
            saida / "paginas_excluidas.csv", index=False, encoding="utf-8-sig")
        say(f"Páginas excluídas por não responderem como página válida (401, 404, 410, 5xx ou sem resposta): {len(fora)}")
        for _, x in fora.iterrows():
            say(f"  {x.universidade} | {x.tipo_pagina} | {x.url} | {x.status_http or x.erro_status}")
        if len(instavel):
            say(f"Mantidas: fora do ar na reverificação, mas o Lighthouse completou na coleta: {len(instavel)}")
            for _, x in instavel.iterrows():
                say(f"  {x.universidade} | {x.tipo_pagina} | {x.url} | {x.status_http or x.erro_status}")
        ind = ruins[ruins.indeterminada == True]  # noqa: E712
        if len(ind):
            say(f"Mantidas, mas com 403/429 para robô simples (conferir à mão): {len(ind)}")
        ok = ok[~ok.url.isin(fora.url)].copy()
    else:
        say("(status_paginas.csv ausente: código HTTP das páginas não verificado)")
    vio = vio[vio.url.isin(ok.url)]
    n = len(ok)

    links = carregar_links(out, set(ok.url))
    usa_rev = links is not None and "categoria" in links.columns
    if links is not None:
        base_conf = links[links.categoria.isin(CONFIRMADOS)] if usa_rev else links
        ok["links_quebrados_conf"] = ok.url.map(base_conf.groupby("url_pagina").size()).fillna(0)
        nome_links = "links_quebrados_conf"
    else:
        nome_links = "links_quebrados"

    # ------------------------------------------------------------ cobertura
    say(f"Páginas na lista: {len(pag)}; analisadas: {n}; fora da análise: {len(pag) - n}")
    say(f"Universidades: {pag.universidade.nunique()} na lista, {ok.universidade.nunique()} com ao menos uma página analisada")
    say("Páginas por tipo (analisadas): " + ", ".join(f"{k} {v}" for k, v in ok.tipo_pagina.value_counts().items()))
    lh = ok.dropna(subset=["performance_desktop"])
    say(f"Com Lighthouse (desktop e mobile): {len(lh)} páginas")
    say()

    # ------------------------------------------------------------ axe geral
    com = vio.url.nunique()
    say(f"Páginas com ao menos uma violação: {com} ({com / n * 100:.1f}%); sem nenhuma: {n - com} ({(n - com) / n * 100:.1f}%)")
    say(f"Violações por página: média {ok.violacoes_axe.mean():.1f}, mediana {ok.violacoes_axe.median():.0f}, máx. {ok.violacoes_axe.max():.0f}")
    say(f"Elementos afetados por página: mediana {ok.elementos_afetados.median():.0f}")
    say("Ocorrências por impacto: " + ", ".join(f"{k} {v}" for k, v in vio.impacto.value_counts().items()))
    say("Ocorrências por nível WCAG: " + ", ".join(f"{k} {v}" for k, v in vio.nivel.fillna('sem nível').value_counts().items()))
    home = ok[ok.tipo_pagina == "inicial"]
    say(f"Páginas iniciais: {len(home)}; sem violação: {(home.violacoes_axe == 0).sum()}")
    por_univ_limpa = ok.groupby("universidade").violacoes_axe.max().eq(0).sum()
    say(f"Universidades em que nenhuma página analisada teve violação: {por_univ_limpa}")
    say()

    # ------------------------------------------------------------ por regra
    regras = (vio.groupby("regra")
              .agg(descricao=("descricao", "first"), impacto=("impacto", "first"),
                   criterios=("criterios_wcag", "first"), nivel=("nivel", "first"),
                   paginas=("url", "nunique"), universidades=("universidade", "nunique"),
                   elementos=("elementos", "sum"))
              .sort_values("paginas", ascending=False))
    regras["pct_paginas"] = (regras.paginas / n * 100).round(1)
    regras["pct_universidades"] = (regras.universidades / ok.universidade.nunique() * 100).round(1)
    regras.to_csv(saida / "tabela_regras.csv", encoding="utf-8-sig")
    say(f"Regras distintas violadas: {len(regras)}")
    say("Dez mais frequentes (% das páginas / n.º de universidades):")
    for r, x in regras.head(10).iterrows():
        say(f"  {r:<22} {x.pct_paginas:5.1f}%  {x.universidades:>3} univ.  [{x.criterios}, nível {x.nivel}, {x.impacto}]")
    say()

    crit = (vio.assign(c=vio.criterios_wcag.fillna("").str.split(r"[;,| ]+"))
            .explode("c").query("c != ''")
            .groupby("c").agg(paginas=("url", "nunique"), universidades=("universidade", "nunique"))
            .sort_values("paginas", ascending=False))
    crit["pct_paginas"] = (crit.paginas / n * 100).round(1)
    crit.to_csv(saida / "tabela_criterios.csv", encoding="utf-8-sig")

    # ------------------------------------------------------------ por universidade
    agg = {
        "paginas": ("url", "count"),
        "violacoes": ("violacoes_axe", "mean"),
        "elementos": ("elementos_afetados", "mean"),
        "criticas": ("criticas", "mean"),
        "lh_acess_desktop": ("acessibilidade_desktop", "mean"),
        "lh_desemp_desktop": ("performance_desktop", "mean"),
        "lh_desemp_mobile": ("performance_mobile", "mean"),
        "lh_boas_praticas_desktop": ("boas_praticas_desktop", "mean"),
        "lh_seo_desktop": ("seo_desktop", "mean"),
        "links_quebrados": (nome_links, "mean"),
        "cabecalhos_seguranca": ("cabecalhos_seguranca", "mean"),
    }
    univ = ok.groupby(["universidade", "regiao"], as_index=False).agg(**agg)
    seg = (ok.groupby("universidade")
           .agg(cert_valido=("cert_valido", "all"), https_final=("https_final", "all"))
           .reset_index())
    h = home.set_index("universidade")
    univ["home_cert_valido"] = univ.universidade.map(h.cert_valido)
    univ["home_redireciona_https"] = univ.universidade.map(h.http_redireciona_https)
    porte_arq = out / "porte.csv"
    if porte_arq.exists():  # gerado por porte.py (tercis de matrículas do INEP)
        pt = pd.read_csv(porte_arq).set_index("universidade")
        univ["porte"] = univ.universidade.map(pt.porte)
        univ["matriculas"] = univ.universidade.map(pt.matriculas)
    elif ok.porte.notna().any():
        univ["porte"] = univ.universidade.map(ok.drop_duplicates("universidade").set_index("universidade").porte)
    univ = univ.merge(seg, on="universidade").sort_values("violacoes")
    univ.round(2).to_csv(saida / "tabela_universidades.csv", index=False, encoding="utf-8-sig")
    say("Cinco universidades com menos violações por página (média):")
    for _, x in univ.head(5).iterrows():
        say(f"  {x.universidade:<50} {x.violacoes:4.1f}")
    say("Cinco com mais:")
    for _, x in univ.tail(5).iloc[::-1].iterrows():
        say(f"  {x.universidade:<50} {x.violacoes:4.1f}")
    say()

    # ------------------------------------------------------------ regiões e porte
    metricas = ["violacoes", "elementos", "lh_acess_desktop", "lh_desemp_desktop", "lh_desemp_mobile",
                "lh_boas_praticas_desktop", "lh_seo_desktop", "links_quebrados", "cabecalhos_seguranca"]

    def comparar(grupo, arquivo, titulo):
        tab = univ.groupby(grupo)[metricas].mean().round(1)
        tab.insert(0, "universidades", univ.groupby(grupo).size())
        linhas_teste = {}
        say(f"Comparação por {titulo} (unidade: universidade; Kruskal-Wallis):")
        for m in metricas:
            hh, pp = kruskal(univ, m, grupo)
            linhas_teste[m] = round(pp, 3) if pp is not None else None
            if pp is not None:
                say(f"  {m:<26} H = {hh:5.2f}  p = {pp:.3f}")
        tab.loc["p (Kruskal-Wallis)"] = [None] + [linhas_teste[m] for m in metricas]
        tab.to_csv(saida / arquivo, encoding="utf-8-sig")
        say()

    comparar("regiao", "tabela_regioes.csv", "região")
    if "porte" in univ.columns and univ.porte.notna().any():
        comparar("porte", "tabela_porte.csv", "porte")
    else:
        say("Porte não definido (rode porte.py): comparação por porte não feita.")
        say()

    # ------------------------------------------------------------ tipos de página
    tipos = ok.groupby("tipo_pagina").agg(
        paginas=("url", "count"), violacoes_mediana=("violacoes_axe", "median"),
        lh_acess_desktop=("acessibilidade_desktop", "median"),
        lh_desemp_desktop=("performance_desktop", "median"),
        lh_desemp_mobile=("performance_mobile", "median"),
        links_quebrados_mediana=("links_quebrados", "median")).round(1)
    tipos.to_csv(saida / "tabela_tipos.csv", encoding="utf-8-sig")

    # ------------------------------------------------------------ Lighthouse
    say("Lighthouse (média / mediana, páginas com medição):")
    for modo in ("desktop", "mobile"):
        for c in LH_COLS:
            s = lh[f"{c}_{modo}"]
            say(f"  {modo:<8} {NOMES_LH[c]:<15} {s.mean():5.1f} / {s.median():5.1f}")
    say(f"  LCP mobile mediano: {lh.lcp_ms_mobile.median() / 1000:.1f} s; CLS mobile mediano: {lh.cls_mobile.median():.3f}; TBT mobile mediano: {lh.tbt_ms_mobile.median():.0f} ms")
    rho = stats.spearmanr(lh.violacoes_axe, lh.acessibilidade_desktop)[0]
    say(f"Correlação (Spearman) entre violações do axe e nota de acessibilidade do Lighthouse: {rho:.2f}")
    say()

    # ------------------------------------------------------------ segurança e links
    say("Segurança (páginas analisadas):")
    say(f"  certificado inválido: {(~ok.cert_valido).sum()} páginas ({(~ok.cert_valido).mean() * 100:.1f}%); nas páginas iniciais: {(~home.cert_valido).sum()} de {len(home)}")
    say(f"  não terminam em HTTPS: {(~ok.https_final).sum()} páginas; HTTP sem redirecionamento para HTTPS: {(ok.http_redireciona_https == False).sum()} páginas")
    say(f"  cabeçalhos de segurança (de 5): média {ok.cabecalhos_seguranca.mean():.1f}; páginas com nenhum: {(ok.cabecalhos_seguranca == 0).sum()}")
    tot, q = ok.links_testados.sum(), ok.links_quebrados.sum()
    say(f"  links testados: {int(tot)}; marcados como quebrados: {int(q)} ({q / tot * 100:.1f}%); páginas com ao menos um: {(ok.links_quebrados > 0).sum()}")
    detalhar_links(links, usa_rev, say, saida)
    if usa_rev:
        conf = int(base_conf.shape[0])
        say(f"  links confirmados como quebrados: {conf} de {int(tot)} testados ({conf / tot * 100:.1f}%); "
            f"páginas com ao menos um: {int((ok.links_quebrados_conf > 0).sum())}")

    (saida / "resumo.txt").write_text("\n".join(linhas), encoding="utf-8")

    # ------------------------------------------------------------ figuras
    top = regras.head(10).iloc[::-1]
    fig, ax = plt.subplots(figsize=(7.5, 4))
    ax.barh(top.index, top.pct_paginas, color=COR, height=0.6)
    for i, v in enumerate(top.pct_paginas):
        ax.text(v + 1, i, f"{v:.0f}%", va="center", fontsize=9)
    ax.set_xlabel("Páginas com a violação (%)")
    ax.set_xlim(0, max(top.pct_paginas) * 1.12)
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    fig.savefig(saida / "fig_regras.png", dpi=200)
    plt.close(fig)

    ordem = ["Norte", "Nordeste", "Centro-Oeste", "Sudeste", "Sul"]
    ordem = [r for r in ordem if r in set(univ.regiao)]
    fig, ax = plt.subplots(figsize=(7, 3.8))
    dados = [univ[univ.regiao == r].violacoes.values for r in ordem]
    bp = ax.boxplot(dados, tick_labels=[f"{r}\n(n={len(d)})" for r, d in zip(ordem, dados)],
                    widths=0.5, patch_artist=True, medianprops={"color": "black"},
                    showfliers=True)
    for b in bp["boxes"]:
        b.set(facecolor=COR_2, edgecolor="#4a5560")
    ax.set_ylabel("Violações por página (média da universidade)")
    ax.grid(axis="x", visible=False)
    fig.tight_layout()
    fig.savefig(saida / "fig_regioes.png", dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 3.8))
    larg = 0.36
    x = range(len(LH_COLS))
    med_d = [lh[f"{c}_desktop"].median() for c in LH_COLS]
    med_m = [lh[f"{c}_mobile"].median() for c in LH_COLS]
    ax.bar([i - larg / 2 for i in x], med_d, larg - 0.02, color=COR, label="Desktop")
    ax.bar([i + larg / 2 for i in x], med_m, larg - 0.02, color=COR_2, label="Mobile")
    for i, (a, b) in enumerate(zip(med_d, med_m)):
        ax.text(i - larg / 2, a + 1, f"{a:.0f}", ha="center", fontsize=9)
        ax.text(i + larg / 2, b + 1, f"{b:.0f}", ha="center", fontsize=9)
    ax.set_xticks(list(x), [NOMES_LH[c] for c in LH_COLS])
    ax.set_ylim(0, 105)
    ax.set_ylabel("Nota mediana (0 a 100)")
    ax.grid(axis="x", visible=False)
    ax.legend(frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2)
    fig.tight_layout()
    fig.savefig(saida / "fig_lighthouse.png", dpi=200)
    plt.close(fig)

    print(f"\nTabelas e figuras em {saida}")


if __name__ == "__main__":
    main()