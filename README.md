# Avaliação automatizada dos portais dos NITs das universidades federais

Código e dados do Trabalho de Conclusão de Curso **"Avaliação automatizada de acessibilidade e qualidade técnica dos portais dos Núcleos de Inovação Tecnológica das universidades federais brasileiras"**, apresentado ao curso de Sistemas de Informação da Universidade Federal dos Vales do Jequitinhonha e Mucuri (UFVJM) em 2026.

- **Autor:** Marcus Vinícius de Oliveira Pinto
- **Orientador:** Prof. Dr. Alessandro Vivas Andrade

## O que o projeto faz

Um *pipeline* em Python que, para cada página da lista:

- avalia a acessibilidade com o [axe-core](https://github.com/dequelabs/axe-core), segundo os critérios A e AA da WCAG 2.2;
- mede desempenho, acessibilidade, boas práticas e SEO com o [Lighthouse](https://developer.chrome.com/docs/lighthouse/overview), nos modos *desktop* e móvel;
- verifica HTTPS, validade do certificado, redirecionamento de HTTP para HTTPS e cinco cabeçalhos de segurança;
- testa os links da página (até 60 por página).

A coleta foi feita entre 13 e 16 de novembro de 2026, em 288 páginas dos portais dos NITs de 68 universidades federais. Foram avaliadas 276 páginas de 67 universidades.

## Principais resultados

- 94,2% das páginas têm ao menos uma violação dos critérios A e AA da WCAG 2.2.
- Violações mais frequentes: link sem texto identificável (65,6% das páginas), contraste insuficiente (62,0%) e alvo de toque menor que 24 px (36,2%).
- Nota mediana de desempenho do Lighthouse: 88 no *desktop* e 70,5 no móvel; LCP mediano no móvel de 5,6 s.
- 31,5% das páginas não enviam nenhum dos cinco cabeçalhos de segurança verificados.
- 2,5% dos links testados levam a páginas de erro, depois de uma segunda verificação.
- Não há diferença estatisticamente significativa entre regiões nem entre portes de universidade (Kruskal-Wallis, 5%).

Detalhes no Capítulo 5 do TCC.

## Estrutura

| Arquivo ou pasta | Conteúdo |
|---|---|
| `pipeline.py` | Etapas centrais: `discover` (descoberta das páginas), `run` (coleta) e `consolidate` (tabelas) |
| `verificar_urls.py` | Testa os endereços do levantamento inicial |
| `relatorio_erros.py` | Lista e classifica as medições que falharam |
| `reverificar.py` | Verifica o código HTTP das páginas e testa de novo os links que falharam |
| `porte.py` | Classifica as universidades por porte (tercis de matrículas de graduação do Censo da Educação Superior) |
| `analise.py` | Gera as tabelas, os testes estatísticos e as figuras |
| `nits_levantamento.csv` | Levantamento dos portais dos NITs, por universidade |
| `urls_completo.csv` | Lista final de páginas avaliadas |
| `resultados/raw/` | Um arquivo JSON por medição (dados brutos) |
| `resultados/paginas.csv` | Uma linha por página, com todas as métricas |
| `resultados/violacoes.csv` | Uma linha por violação de acessibilidade |
| `resultados/analise/` | Tabelas, figuras e `resumo.txt` usados no texto |

## Como reproduzir

Testado no Ubuntu 26.04 com Python 3.14 e Node.js 26.

```bash
# 1. Dependências
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install --with-deps chromium
npm install            # instala axe-core e lighthouse (package.json)

# 2. Descoberta das páginas (a partir das páginas iniciais) e revisão manual da lista
python pipeline.py discover --input urls.csv --out-csv urls_completo.csv

# 3. Coleta (retomável: pode interromper e rodar de novo)
python pipeline.py run --input urls_completo.csv --out resultados
python pipeline.py run --input urls_completo.csv --out resultados --refazer-erros

# 4. Consolidação e verificações complementares
python pipeline.py consolidate --out resultados --input urls_completo.csv
python reverificar.py paginas --input urls_completo.csv --out resultados
python analise.py resultados          # gera resultados/analise/tabela_links_quebrados.csv
python reverificar.py links --out resultados

# 5. Porte das universidades (precisa do zip de microdados do Censo da Educação Superior, INEP)
python porte.py --zip microdados_censo_da_educacao_superior_2024.zip --input urls_completo.csv --out resultados

# 6. Análise final
python analise.py resultados
```

Observação: na rede usada na coleta, alguns servidores não respondiam por IPv6. A coleta foi feita só por IPv4 (`sudo sysctl -w net.ipv6.conf.all.disable_ipv6=1`). Lembre de reativar depois (`=0`).

Os resultados representam a situação dos portais na data da coleta. Uma nova execução vai refletir o estado atual dos sítios.

## Como citar

PINTO, Marcus Vinícius de Oliveira. *Avaliação automatizada de acessibilidade e qualidade técnica dos portais dos Núcleos de Inovação Tecnológica das universidades federais brasileiras*. 2026. Trabalho de Conclusão de Curso (Bacharelado em Sistemas de Informação) – Universidade Federal dos Vales do Jequitinhonha e Mucuri, Diamantina, 2026.

## Licença

- Código: [MIT](LICENSE).
- Dados (`*.csv` e pasta `resultados/`): [CC BY 4.0](LICENSE-DADOS.md). Pode reutilizar, desde que cite este trabalho.
