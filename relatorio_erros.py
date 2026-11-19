#!/usr/bin/env python3
"""
Resumo dos erros da coleta e do período em que ela ocorreu.

Uso (dentro de ~/tcc-nits, com o venv ativado):
  python relatorio_erros.py resultados

Grava resultados/erros.csv e imprime:
  - início, fim e duração aproximada da coleta;
  - quantas medições falharam, por etapa e por tipo de erro;
  - universidades com mais falhas e portais em que nenhuma página abriu.
"""
import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd


def classe(msg: str) -> str:
    m = (msg or "").lower()
    if "err_name_not_resolved" in m or "could not resolve" in m:
        return "DNS (nome não resolvido)"
    if "timeout" in m:
        return "timeout"
    if "err_cert" in m or "ssl" in m or "certificate" in m:
        return "certificado/SSL"
    if "err_connection" in m or "err_empty_response" in m or "connection" in m:
        return "conexão recusada ou interrompida"
    return "outro"


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    raw = out / "raw"
    arquivos = sorted(raw.glob("*.json"))
    if not arquivos:
        sys.exit(f"Nenhum resultado em {raw}")

    erros, paginas, datas = [], {}, []
    for f in arquivos:
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("coletado_em"):
            datas.append(dt.datetime.fromisoformat(d["coletado_em"]))
        if f.name.endswith("_base.json"):
            etapa = "base (axe, segurança, links)"
            paginas[d["url"]] = {"universidade": d.get("universidade"), "ok": "erro" not in d}
        else:
            etapa = f"lighthouse {d.get('modo', '?')}"
        if "erro" in d:
            msg = " ".join(str(d["erro"]).split())
            erros.append({"universidade": d.get("universidade"), "tipo_pagina": d.get("tipo_pagina"),
                          "url": d.get("url"), "etapa": etapa, "classe": classe(msg), "erro": msg[:160]})

    if datas:
        ini, fim = min(datas), max(datas)
        print(f"Primeira medição: {ini:%d/%m/%Y %H:%M}")
        print(f"Última medição:   {fim:%d/%m/%Y %H:%M}")
        print(f"Duração aproximada: {(fim - ini).total_seconds() / 3600:.1f} h\n")

    df = pd.DataFrame(erros, columns=["universidade", "tipo_pagina", "url", "etapa", "classe", "erro"])
    df.to_csv(out / "erros.csv", index=False, encoding="utf-8-sig")
    n_pag = len(paginas)
    n_base_ruim = sum(1 for p in paginas.values() if not p["ok"])
    print(f"{n_pag} páginas; {n_base_ruim} com erro na etapa base; {len(df)} medições com erro no total.\n")
    if df.empty:
        print("Nenhum erro registrado.")
        return

    print("Erros por etapa e tipo:")
    print(df.groupby(["etapa", "classe"]).size().to_string(), "\n")

    print("Universidades com mais falhas:")
    print(df.groupby("universidade").size().sort_values(ascending=False).head(15).to_string(), "\n")

    por_univ = {}
    for p in paginas.values():
        por_univ.setdefault(p["universidade"], []).append(p["ok"])
    mortas = [u for u, oks in por_univ.items() if not any(oks)]
    print("Portais em que nenhuma página abriu na etapa base:",
          ", ".join(sorted(mortas)) if mortas else "nenhum")
    print(f"\nLista completa em {out / 'erros.csv'}")


if __name__ == "__main__":
    main()