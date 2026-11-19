#!/usr/bin/env python3
"""
Verifica se as URLs de um CSV respondem, seguindo redirecionamentos.

Uso:
  python verificar_urls.py nits_levantamento.csv   # grava nits_levantamento_verificado.csv
  python verificar_urls.py urls.csv                # funciona também com a coluna "url"

Testa as colunas que existirem entre: url_nit, url_candidata, url.
Para cada uma acrescenta <coluna>_status, <coluna>_final e <coluna>_erro.
Ao final lista as linhas em que nenhuma URL respondeu com sucesso (status 200 a 399).
"""
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
UA = "Mozilla/5.0 (X11; Linux x86_64) AvaliacaoNITs-TCC/1.0"
COLUNAS_URL = ["url_nit", "url_candidata", "url"]


def checar(url) -> dict:
    if not isinstance(url, str) or not url.strip():
        return {"status": None, "final": None, "erro": ""}
    url = url.strip()
    for verify in (True, False):  # tenta com certificado; se falhar, sem (e registra)
        try:
            r = requests.get(url, timeout=25, headers={"User-Agent": UA},
                             allow_redirects=True, verify=verify)
            return {"status": r.status_code, "final": r.url,
                    "erro": "" if verify else "certificado_invalido"}
        except requests.exceptions.SSLError:
            continue
        except Exception as e:
            return {"status": None, "final": None, "erro": type(e).__name__}
    return {"status": None, "final": None, "erro": "SSLError"}


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    entrada = Path(sys.argv[1])
    df = pd.read_csv(entrada, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    colunas = [c for c in COLUNAS_URL if c in df.columns]
    if not colunas:
        sys.exit(f"Nenhuma coluna de URL encontrada. Colunas do arquivo: {list(df.columns)}")

    # testa cada URL distinta uma única vez
    unicas = sorted({u.strip() for c in colunas for u in df[c] if u.strip()})
    print(f"Testando {len(unicas)} URLs distintas (colunas: {', '.join(colunas)})...", flush=True)
    with ThreadPoolExecutor(max_workers=8) as ex:
        resultados = dict(zip(unicas, ex.map(checar, unicas)))

    for c in colunas:
        r = [resultados.get(u.strip(), {"status": None, "final": None, "erro": ""}) for u in df[c]]
        df[f"{c}_status"] = [x["status"] for x in r]
        df[f"{c}_final"] = [x["final"] for x in r]
        df[f"{c}_erro"] = [x["erro"] for x in r]

    def ok(linha) -> bool:
        return any(isinstance(linha[f"{c}_status"], (int, float)) and
                   200 <= linha[f"{c}_status"] < 400 for c in colunas)

    df["alguma_url_ok"] = df.apply(ok, axis=1)
    saida = entrada.with_name(entrada.stem + "_verificado.csv")
    df.to_csv(saida, index=False, encoding="utf-8-sig")

    print(f"\n{int(df['alguma_url_ok'].sum())} de {len(df)} linhas têm pelo menos uma URL respondendo. "
          f"Resultado em {saida}")
    ruins = df[~df["alguma_url_ok"]]
    if len(ruins):
        print(f"\nPara conferir à mão ({len(ruins)} linhas):")
        for _, l in ruins.iterrows():
            nome = l.get("sigla") or l.get("universidade", "")
            partes = []
            for c in colunas:
                if str(l[c]).strip():
                    st = l[f"{c}_status"]
                    if pd.isna(st) or st == "":
                        desc = l[f"{c}_erro"] or "sem resposta"
                    else:
                        desc = str(int(st))
                    partes.append(f"{c}: {desc}")
            print(f"  {nome:<10} " + (" | ".join(partes) if partes else "sem URL cadastrada"))


if __name__ == "__main__":
    main()