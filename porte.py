#!/usr/bin/env python3
"""
Classifica as universidades por porte, em tercis do número de matrículas de
graduação do Censo da Educação Superior (INEP).

Uso (dentro de ~/tcc-nits, com o venv ativado):
  python porte.py --ano 2024 --input urls_completo.csv --out resultados
  # se o download falhar, baixe o .zip pelo navegador na página de microdados
  # do INEP e informe o caminho:
  python porte.py --zip ~/Downloads/microdados_censo_da_educacao_superior_2024.zip

Grava resultados/porte.csv (universidade, co_ies, nome_inep, matriculas, porte).
Depois disso, 'python analise.py resultados' faz a comparação por porte.
Confira a coluna nome_inep: o pareamento é feito pelo nome da instituição.
"""
import argparse
import io
import sys
import unicodedata
import zipfile
from pathlib import Path

import pandas as pd
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
URL = "https://download.inep.gov.br/microdados/microdados_censo_da_educacao_superior_{ano}.zip"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").upper()
    s = s.split(" - ")[0]                 # tira a sigla no fim: "... DE ITAJUBA - UNIFEI"
    s = " ".join(s.replace("-", " ").split())
    return s.removeprefix("FUNDACAO ")    # "FUNDACAO UNIVERSIDADE FEDERAL DO PAMPA"


def abrir_csv(z: zipfile.ZipFile, trecho: str, colunas=None) -> pd.DataFrame:
    nomes = [n for n in z.namelist() if trecho in n.upper() and n.upper().endswith(".CSV")]
    if not nomes:
        sys.exit(f"Arquivo com '{trecho}' não encontrado no zip. Conteúdo: {z.namelist()[:20]}")
    with z.open(nomes[0]) as f:
        cab = pd.read_csv(f, sep=";", encoding="latin-1", nrows=0).columns
    if colunas:
        faltam = [c for c in colunas if c not in cab]
        if faltam:
            sys.exit(f"Colunas {faltam} não existem em {nomes[0]}. Colunas disponíveis: {list(cab)[:60]}")
    with z.open(nomes[0]) as f:
        return pd.read_csv(f, sep=";", encoding="latin-1", usecols=colunas, low_memory=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ano", type=int, default=2024)
    ap.add_argument("--zip", help="caminho do .zip já baixado")
    ap.add_argument("--input", default="urls_completo.csv")
    ap.add_argument("--out", default="resultados")
    a = ap.parse_args()

    if a.zip:
        z = zipfile.ZipFile(Path(a.zip).expanduser())
    else:
        url = URL.format(ano=a.ano)
        print(f"Baixando {url} (pode demorar alguns minutos)...")
        r = requests.get(url, timeout=600, verify=False)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))

    ies = abrir_csv(z, "_IES_", ["CO_IES", "NO_IES", "SG_IES"])
    cab_cursos = ["CO_IES", "QT_MAT", "TP_NIVEL_ACADEMICO"]
    cur = abrir_csv(z, "CURSOS", cab_cursos)
    cur = cur[cur.TP_NIVEL_ACADEMICO == 1]  # 1 = graduação
    mat = cur.groupby("CO_IES").QT_MAT.sum()
    ies["matriculas"] = ies.CO_IES.map(mat)
    ies["chave"] = ies.NO_IES.map(norm)
    ies = ies.sort_values("matriculas", ascending=False).drop_duplicates("chave")

    univ = pd.read_csv(a.input).universidade.drop_duplicates()
    df = pd.DataFrame({"universidade": univ, "chave": univ.map(norm)})
    df = df.merge(ies[["chave", "CO_IES", "NO_IES", "matriculas"]], on="chave", how="left")
    df = df.rename(columns={"CO_IES": "co_ies", "NO_IES": "nome_inep"}).drop(columns="chave")

    sem = df[df.matriculas.isna()]
    if len(sem):
        print(f"\n{len(sem)} universidades sem correspondência pelo nome:")
        for u in sem.universidade:
            pal = [w for w in norm(u).split() if len(w) > 3 and w not in ("UNIVERSIDADE", "FEDERAL")]
            cand = ies[ies.chave.map(lambda c: all(w in c for w in pal[-2:]))].NO_IES.tolist()[:4]
            print(f"  {u}  | candidatos no INEP: {cand}")
        print("Corrija o nome em urls_completo.csv ou me envie esta lista.")

    ok = df.matriculas.notna()
    df.loc[ok, "porte"] = pd.qcut(df.loc[ok, "matriculas"], 3, labels=["pequeno", "médio", "grande"]).astype(str)
    out = Path(a.out) / "porte.csv"
    df.sort_values("matriculas", ascending=False).to_csv(out, index=False, encoding="utf-8-sig")
    lim = df.loc[ok].groupby("porte").matriculas.agg(["count", "min", "max"]).sort_values("min")
    print(f"\nCenso {a.ano}. Faixas (matrículas de graduação):")
    print(lim.to_string())
    print(f"\nGravado em {out}")


if __name__ == "__main__":
    main()