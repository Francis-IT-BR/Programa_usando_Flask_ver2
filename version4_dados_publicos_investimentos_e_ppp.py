import unicodedata
import pandas as pd
import requests
import os
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ESTADOS = {"MG": 31, "RJ": 33, "SP": 35}
ANOS = [2022, 2023, 2024]

BASE_SICONFI = "https://apidatalake.tesouro.gov.br/ords/siconfi/tt"
BASE_BCB = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados"


def criar_sessao() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=4,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.headers.update({"Accept": "application/json"})
    return session


def _normalizar(texto: str) -> str:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", str(texto))
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sem_acento.upper().split())


def obter_df_siconfi(session: requests.Session, endpoint: str, params: dict) -> pd.DataFrame:
    resp = session.get(f"{BASE_SICONFI}/{endpoint}", params=params, timeout=30)
    resp.raise_for_status()
    return pd.DataFrame(resp.json().get("items", []))


def extrair_receita_dca(df_rec: pd.DataFrame) -> float | None:
    if df_rec.empty:
        return None
    df = df_rec.copy()
    df["cod_norm"] = df.get("cod_conta", "").astype(str).str.strip().str.upper()
    df["conta_norm"] = df.get("conta", "").map(_normalizar)
    df["valor_num"] = pd.to_numeric(df.get("valor"), errors="coerce")

    alvo = df[
        df["cod_norm"].isin(["TOTALRECEITAS", "RO1.0.0.0.00.0.0"])
        | df["conta_norm"].str.contains("TOTAL DAS RECEITAS|RECEITAS CORRENTES E DE CAPITAL", regex=True, na=False)
    ]
    if alvo.empty:
        return None
    return float(alvo["valor_num"].max())


def extrair_despesa_total_dca(df_desp: pd.DataFrame) -> float | None:
    if df_desp.empty:
        return None
    df = df_desp.copy()
    df["cod_norm"] = df.get("cod_conta", "").astype(str).str.strip().str.upper()
    df["conta_norm"] = df.get("conta", "").map(_normalizar)
    df["coluna_norm"] = df.get("coluna", "").map(_normalizar)
    df["valor_num"] = pd.to_numeric(df.get("valor"), errors="coerce")

    # Prioriza total geral de despesas; se houver coluna de estágio, prefere Empenhadas ou Liquidadas
    alvo = df[
        df["cod_norm"].isin(["TOTALDESPESAS", "DO3.0.00.00.00.00"])
        | df["conta_norm"].str.contains("TOTAL DAS DESPESAS", na=False)
    ]
    if alvo.empty:
        return None

    liquidadas = alvo[alvo["coluna_norm"].str.contains("LIQUIDAD", na=False)]
    if not liquidadas.empty:
        return float(liquidadas["valor_num"].max())
    return float(alvo["valor_num"].max())


def extrair_investimentos_liquidados(df_desp: pd.DataFrame) -> float | None:
    if df_desp.empty:
        return None
    df = df_desp.copy()
    df["cod_norm"] = df.get("cod_conta", "").astype(str).str.strip().str.upper()
    df["conta_norm"] = df.get("conta", "").map(_normalizar)
    df["coluna_norm"] = df.get("coluna", "").map(_normalizar)
    df["valor_num"] = pd.to_numeric(df.get("valor"), errors="coerce")

    gnd4 = df[
        df["cod_norm"].isin(["DO4.4.00.00.00.00", "4.4.00.00.00.00"])
        | (df["conta_norm"].str.contains("INVESTIMENTOS", na=False) & ~df["conta_norm"].str.contains("INVERSOES", na=False))
    ]
    if gnd4.empty:
        return None

    liquidadas = gnd4[gnd4["coluna_norm"].str.contains("LIQUIDAD", na=False)]
    base = liquidadas if not liquidadas.empty else gnd4
    return float(base["valor_num"].max())


def coletar_dados_completos() -> pd.DataFrame:
    session = criar_sessao()

    inicio, fim = f"01/01/{min(ANOS)}", f"31/12/{max(ANOS)}"

    df_ipca_raw = pd.DataFrame(
        session.get(
            BASE_BCB.format(codigo=433),
            params={"formato": "json", "dataInicial": inicio, "dataFinal": fim},
            timeout=30,
        ).json()
    )
    df_ipca_raw["ano"] = pd.to_datetime(df_ipca_raw["data"], format="%d/%m/%Y").dt.year
    df_ipca_raw["valor"] = df_ipca_raw["valor"].astype(float)
    ipca_anual = (
        df_ipca_raw.groupby("ano")["valor"]
        .apply(lambda s: round(((1 + s / 100).prod() - 1) * 100, 2))
        .rename("ipca_anual_pct")
    )

    df_selic_raw = pd.DataFrame(
        session.get(
            BASE_BCB.format(codigo=432),
            params={"formato": "json", "dataInicial": inicio, "dataFinal": fim},
            timeout=30,
        ).json()
    )
    df_selic_raw["ano"] = pd.to_datetime(df_selic_raw["data"], format="%d/%m/%Y").dt.year
    selic_anual = (
        df_selic_raw.assign(valor=df_selic_raw["valor"].astype(float))
        .groupby("ano")["valor"]
        .mean()
        .round(2)
        .rename("selic_media_pct")
    )

    df_pib_raw = pd.DataFrame(
        session.get(
            BASE_BCB.format(codigo=1207),
            params={"formato": "json", "dataInicial": inicio, "dataFinal": fim},
            timeout=30,
        ).json()
    )
    df_pib_raw["ano"] = pd.to_datetime(df_pib_raw["data"], format="%d/%m/%Y").dt.year
    pib_anual = (df_pib_raw.set_index("ano")["valor"].astype(float) / 1e3).rename("pib_brasil_bi")

    df_macro = pd.concat([ipca_anual, selic_anual, pib_anual], axis=1).reset_index()

    registros = []
    for uf, id_ente in ESTADOS.items():
        for ano in ANOS:
            df_rgf = obter_df_siconfi(
                session,
                "rgf",
                {
                    "an_exercicio": ano,
                    "in_periodicidade": "Q",
                    "nr_periodo": 3,
                    "co_tipo_demonstrativo": "RGF",
                    "no_anexo": "RGF-Anexo 01",
                    "co_poder": "E",
                    "id_ente": id_ente,
                },
            )
            rcl = None
            if not df_rgf.empty:
                filtro_rcl = df_rgf[
                    df_rgf["conta"].map(_normalizar).str.contains("RECEITA CORRENTE LIQUIDA", na=False)
                    & ~df_rgf["conta"].map(_normalizar).str.contains("AJUSTADA", na=False)
                ]
                if not filtro_rcl.empty:
                    rcl = float(pd.to_numeric(filtro_rcl.iloc[0]["valor"], errors="coerce"))

            df_rec = obter_df_siconfi(
                session,
                "dca",
                {"an_exercicio": ano, "no_anexo": "DCA-Anexo I-C", "id_ente": id_ente},
            )
            arrecadacao = extrair_receita_dca(df_rec)

            df_desp = obter_df_siconfi(
                session,
                "dca",
                {"an_exercicio": ano, "no_anexo": "DCA-Anexo I-D", "id_ente": id_ente},
            )
            despesa = extrair_despesa_total_dca(df_desp)
            investimentos = extrair_investimentos_liquidados(df_desp)

            registros.append(
                {
                    "uf": uf,
                    "id_ente": id_ente,
                    "ano": ano,
                    "rcl_bi": rcl,
                    "arrecadacao_total_bi": arrecadacao,
                    "despesa_total_bi": despesa,
                    "investimentos_bi": investimentos,
                }
            )

    df_fiscal = pd.DataFrame(registros)

    colunas_bi = ["rcl_bi", "arrecadacao_total_bi", "despesa_total_bi", "investimentos_bi"]
    df_fiscal[colunas_bi] = df_fiscal[colunas_bi] / 1e9

    df_final = df_fiscal.merge(df_macro, on="ano", how="left")
    df_final["resultado_orcamentario_bi"] = (
        df_final["arrecadacao_total_bi"] - df_final["despesa_total_bi"]
    )
    df_final["investimentos_sobre_rcl_pct"] = (
        df_final["investimentos_bi"] / df_final["rcl_bi"]
    ) * 100

    colunas_arredondar = colunas_bi + [
        "resultado_orcamentario_bi",
        "pib_brasil_bi",
        "investimentos_sobre_rcl_pct",
    ]
    df_final[colunas_arredondar] = df_final[colunas_arredondar].round(2)

    return df_final


def formatar_para_exibicao(df: pd.DataFrame) -> pd.DataFrame:
    """Cria cópia formatada para impressão no terminal, trocando NaN por 'N/D'."""
    df_fmt = df.copy()
    for col in df_fmt.select_dtypes(include=["float", "int"]).columns:
        if col == "ano" or col == "id_ente":
            continue
        df_fmt[col] = df_fmt[col].map(lambda v: "N/D" if pd.isna(v) else f"{v:,.2f}")
    return df_fmt.rename(columns={"pib_brasil_bi": "        pib_brasil_bi"})

"""import unicodedata
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry"""

ESTADOS = {"MG": 31, "RJ": 33, "SP": 35}
BASE_SICONFI = "https://apidatalake.tesouro.gov.br/ords/siconfi/tt"


def _normalizar(texto: str) -> str:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", str(texto))
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sem_acento.upper().split())


def criar_sessao_siconfi() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=4,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.headers.update({"Accept": "application/json"})
    return session


def buscar_investimentos_por_area(
    session: requests.Session,
    uf: str,
    id_ente: int,
    ano: int,
    estagio: str = "LIQUIDAD",
) -> pd.DataFrame:
    """
    Busca despesas por área/função no DCA-Anexo I-E para um estado e ano.
    Prioriza Investimentos (GND 4) no estágio informado; se não houver recorte
    de GND 4 por função no anexo, retorna o total da função no estágio indicado.
    """
    resp = session.get(
        f"{BASE_SICONFI}/dca",
        params={
            "an_exercicio": ano,
            "no_anexo": "DCA-Anexo I-E",
            "id_ente": id_ente,
        },
        timeout=30,
    )
    resp.raise_for_status()
    items = resp.json().get("items", [])
    if not items:
        return pd.DataFrame(columns=["uf", "ano", "area", "valor_bi", "recorte"])

    df = pd.DataFrame(items)
    df["conta_norm"] = df.get("conta", "").map(_normalizar)
    df["cod_norm"] = df.get("cod_conta", "").astype(str).str.strip().str.upper()
    df["coluna_norm"] = df.get("coluna", "").map(_normalizar)
    df["valor_num"] = pd.to_numeric(df.get("valor"), errors="coerce")

    df_estagio = df[df["coluna_norm"].str.contains(estagio, na=False)].copy()
    if df_estagio.empty:
        df_estagio = df.copy()

    # Tenta filtrar linhas ligadas a Investimentos (GND 4)
    gnd4 = df_estagio[
        df_estagio["cod_norm"].str.contains(r"\.4\.|\.4$", regex=True, na=False)
        | (
            df_estagio["conta_norm"].str.contains("INVESTIMENTOS", na=False)
            & ~df_estagio["conta_norm"].str.contains("INVERSOES", na=False)
        )
    ]

    if not gnd4.empty:
        base = gnd4
        recorte = "GND 4 - Investimentos"
    else:
        # Fallback: funções orçamentárias (códigos de 2 dígitos ou DFxx, excluindo totais gerais)
        base = df_estagio[
            ~df_estagio["conta_norm"].str.startswith(("TOTAL", "EXCETO", "INTRA"))
        ]
        recorte = "Função Orçamentária (Total)"

    agrupado = (
        base.groupby("conta", as_index=False)["valor_num"]
        .sum()
        .assign(
            uf=uf,
            ano=ano,
            area=lambda d: d["conta"].astype(str).str.strip(),
            valor_bi=lambda d: (d["valor_num"] / 1e9).round(2),
            recorte=recorte,
        )
        .sort_values("valor_bi", ascending=False)
    )

    # Remove linhas zeradas em bilhões para limpar a visualização
    agrupado = agrupado[agrupado["valor_bi"] > 0]
    return agrupado[["uf", "ano", "area", "valor_bi", "recorte"]].reset_index(drop=True)


def exibir_investimentos_categorizados_terminal(df_areas: pd.DataFrame) -> None:
    """Imprime tabela alinhada por área no terminal com formatação numérica clara."""
    if df_areas.empty:
        print("Nenhum dado categorizado encontrado para os filtros informados.")
        return

    print(f"{'UF':<4} {'Ano':<6} {'Área / Função Orçamentária':<46} {'Valor (R$ bi)':>14} {'Recorte':<26}")
    print("-" * 102)

    for row in df_areas.itertuples(index=False):
        area_curta = (row.area[:43] + "...") if len(row.area) > 46 else row.area
        print(
            f"{row.uf:<4} {row.ano:<6} {area_curta:<46} "
            f"{row.valor_bi:>14,.2f} {row.recorte:<26}"
        )

    df_resultado.to_csv("financas_estaduais_mg_rj_sp_investimentos.csv", index=False)
    frames_areas = []
    for uf, id_ente in ESTADOS.items():
        for ano in ANOS:
            frames_areas.append(buscar_investimentos_por_area(session=criar_sessao(), uf=uf, id_ente=id_ente, ano=ano))
    df_areas_total = pd.concat(frames_areas, ignore_index=True) if frames_areas else pd.DataFrame()
    if not df_areas_total.empty:
        df_areas_total.to_csv("investimentos_por_area_mg_rj_sp.csv", index=False)

def exibir_painel_por_estado(
    df_resumo: pd.DataFrame,
    df_areas: pd.DataFrame,
    ordem_estados: list[str] | None = None,
) -> None:
    """Agrupa e exibe os indicadores anuais e as áreas de investimento bloco a bloco por UF."""
    estados = ordem_estados or sorted(df_resumo["uf"].dropna().unique())

    for uf in estados:
        sub_resumo = df_resumo[df_resumo["uf"] == uf].sort_values("ano")
        sub_areas = df_areas[df_areas["uf"] == uf].sort_values(["ano", "valor_bi"], ascending=[True, False])

        print("=" * 104)
        print(f"ESTADO: {uf}")
        print("=" * 104)

        print("\n[1] Indicadores Fiscais e Econômicos Anuais (R$ bilhões / %)")
        if sub_resumo.empty:
            print("  Sem dados anuais disponíveis para este estado.")
        else:
            cols_visiveis = [
                "ano",
                "rcl_bi",
                "arrecadacao_total_bi",
                "despesa_total_bi",
                "investimentos_bi",
                "resultado_orcamentario_bi",
                "investimentos_sobre_rcl_pct",
                "ipca_anual_pct",
                "selic_media_pct",
                "pib_brasil_bi",
            ]
            cols_existentes = [c for c in cols_visiveis if c in sub_resumo.columns]
            df_bloco = sub_resumo[cols_existentes].copy()
            for col in df_bloco.columns:
                if col == "ano":
                    continue
                df_bloco[col] = df_bloco[col].map(lambda v: "N/D" if pd.isna(v) else f"{v:,.2f}")
            print(df_bloco.to_string(index=False))

        print("\n[2] Investimentos / Despesas por Área")
        if sub_areas.empty:
            print("  Sem dados categorizados por área disponíveis para este estado.")
        else:
            print(f"  {'Ano':<6} {'Área / Função Orçamentária':<46} {'Valor (R$ bi)':>14} {'Recorte':<26}")
            print("  " + "-" * 98)
            for row in sub_areas.itertuples(index=False):
                area_curta = (row.area[:43] + "...") if len(row.area) > 46 else row.area
                print(
                    f"  {row.ano:<6} {area_curta:<46} "
                    f"{row.valor_bi:>14,.2f} {row.recorte:<26}"
                )
        print()
    frames_areas = []
    for uf, id_ente in ESTADOS.items():
        for ano in ANOS:
            frames_areas.append(buscar_investimentos_por_area(session=criar_sessao(), uf=uf, id_ente=id_ente, ano=ano))

# Função Dedicada para Ordenar, Separar Categorias e Exibir Totais por Estado
def exibir_categorias_e_totais_por_estado(
    df_areas: pd.DataFrame,
    ordem_estados: list[str] | None = None,
) -> None:
    """Ordena por estado e ano, separa as categorias por UF e exibe os totais formatados."""
    if df_areas is None or df_areas.empty:
        print("Sem dados de categorias por estado para exibir.")
        return

    df_ord = df_areas.copy()
    df_ord["ano"] = pd.to_numeric(df_ord["ano"], errors="coerce")
    df_ord["valor_bi"] = pd.to_numeric(df_ord["valor_bi"], errors="coerce").fillna(0.0)

    estados = ordem_estados or sorted(df_ord["uf"].dropna().unique())

    for uf in estados:
        df_uf = df_ord[df_ord["uf"] == uf].sort_values(
            ["ano", "valor_bi", "area"],
            ascending=[True, False, True],
        )

        print("=" * 96)
        print(f"UF: {uf} — CATEGORIAS E TOTAIS")
        print("=" * 96)

        if df_uf.empty:
            print("  Nenhum registro encontrado para este estado.\n")
            continue

        total_geral_uf = 0.0

        for ano, df_ano in df_uf.groupby("ano", sort=True):
            subtotal_ano = float(df_ano["valor_bi"].sum())
            total_geral_uf += subtotal_ano

            print(f"\n  Ano: {int(ano)}")
            print(f"  {'Categoria / Área':<52} {'Valor (R$ bi)':>15} {'Recorte':<24}")
            print("  " + "-" * 93)

            for row in df_ano.itertuples(index=False):
                categoria = str(row.area).strip()
                categoria_fmt = (categoria[:49] + "...") if len(categoria) > 52 else categoria
                recorte_fmt = str(row.recorte) if hasattr(row, "recorte") and pd.notna(row.recorte) else "-"
                print(f"  {categoria_fmt:<52} {row.valor_bi:>15,.2f} {recorte_fmt:<24}")

            print("  " + "-" * 93)
            print(f"  {'Subtotal do ano (' + str(int(ano)) + ')':<52} {subtotal_ano:>15,.2f}")

        print("-" * 96)
        print(f"  {'Total acumulado no período (' + uf + ')':<52} {total_geral_uf:>15,.2f}\n")
# Função Nova: Leitura, Soma por Categoria em Cada Estado e Exibição Legível
#import unicodedata
#import pandas as pd
#import requests

ESTADOS_PADRAO = {"MG": 31, "RJ": 33, "SP": 35}
BASE_SICONFI = "https://apidatalake.tesouro.gov.br/ords/siconfi/tt"


def _normalizar_texto(texto: str) -> str:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", str(texto))
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sem_acento.upper().split())


def _padronizar_categoria(nome_conta: str) -> str:
    """Padroniza o rótulo da função/categoria para evitar duplicidade por grafia."""
    limpo = " ".join(str(nome_conta).strip().split())
    norm = _normalizar_texto(limpo)

    mapa_rapido = {
        "SAUDE": "10 - Saúde",
        "EDUCACAO": "12 - Educação",
        "SEGURANCA PUBLICA": "06 - Segurança Pública",
        "TRANSPORTE": "26 - Transporte",
        "URBANISMO": "15 - Urbanismo",
        "ADMINISTRACAO": "04 - Administração",
        "SANEAMENTO": "17 - Saneamento",
        "ASSISTENCIA SOCIAL": "08 - Assistência Social",
        "TRABALHO": "11 - Trabalho",
        "CULTURA": "13 - Cultura",
        "DIREITOS DA CIDADANIA": "14 - Direitos da Cidadania",
        "HABITACAO": "16 - Habitação",
        "GESTAO AMBIENTAL": "18 - Gestão Ambiental",
        "CIENCIA E TECNOLOGIA": "19 - Ciência e Tecnologia",
        "AGRICULTURA": "20 - Agricultura",
        "ORGANIZACAO AGRARIA": "21 - Organização Agrária",
        "INDUSTRIA": "22 - Industria",
        "COMERCIO E SERVICOS": "23 - Comércio e Serviços",
        "COMUNICACOES": "24 - Comunicações",
        "ENERGIA": "25 - Energia",
        "DESPORTO E LAZER": "27 - Desporto e Lazer",
        "ENCARGOS ESPECIAIS": "28 - Encargos Especiais",
    }

    for chave, rotulo in mapa_rapido.items():
        if chave in norm:
            return rotulo
    return limpo


def buscar_e_somar_por_categoria_estado(
    session: requests.Session | None = None,
    df_existente: pd.DataFrame | None = None,
    estados: dict[str, int] | None = None,
    anos: list[int] | None = None,
    estagio: str = "LIQUIDAD",
    apenas_gnd4: bool = False,
    ordem_estados: list[str] | None = None,
) -> pd.DataFrame:
    """
    Lê/busca dados por categoria em cada estado, soma os valores por (uf, categoria)
    em bilhões de Reais e exibe uma tabela legível por estado no terminal.
    """
    mapa_estados = estados or ESTADOS_PADRAO

    if df_existente is not None and not df_existente.empty:
        df_base = df_existente.copy()
        if "area" in df_base.columns and "categoria" not in df_base.columns:
            df_base["categoria"] = df_base["area"].map(_padronizar_categoria)
        elif "categoria" in df_base.columns:
            df_base["categoria"] = df_base["categoria"].map(_padronizar_categoria)
        df_base["valor_bi"] = pd.to_numeric(df_base["valor_bi"], errors="coerce").fillna(0.0)
    else:
        if session is None:
            raise ValueError("Informe `df_existente` ou uma `session` do requests para buscar na API.")
        anos_alvo = anos or [2022, 2023, 2024]
        linhas = []

        for uf, id_ente in mapa_estados.items():
            for ano in anos_alvo:
                resp = session.get(
                    f"{BASE_SICONFI}/dca",
                    params={
                        "an_exercicio": ano,
                        "no_anexo": "DCA-Anexo I-E",
                        "id_ente": id_ente,
                    },
                    timeout=30,
                )
                resp.raise_for_status()
                items = resp.json().get("items", [])
                if not items:
                    continue

                df_raw = pd.DataFrame(items)
                df_raw["conta_norm"] = df_raw.get("conta", "").map(_normalizar_texto)
                df_raw["cod_norm"] = df_raw.get("cod_conta", "").astype(str).str.strip().str.upper()
                df_raw["coluna_norm"] = df_raw.get("coluna", "").map(_normalizar_texto)
                df_raw["valor_num"] = pd.to_numeric(df_raw.get("valor"), errors="coerce")

                df_filtrado = df_raw[df_raw["coluna_norm"].str.contains(estagio, na=False)].copy()
                if df_filtrado.empty:
                    df_filtrado = df_raw.copy()

                if apenas_gnd4:
                    df_filtrado = df_filtrado[
                        df_filtrado["cod_norm"].str.contains(r"\.4\.|\.4$", regex=True, na=False)
                        | (
                            df_filtrado["conta_norm"].str.contains("INVESTIMENTOS", na=False)
                            & ~df_filtrado["conta_norm"].str.contains("INVERSOES", na=False)
                        )
                    ]
                else:
                    df_filtrado = df_filtrado[
                        ~df_filtrado["conta_norm"].str.startswith(("TOTAL", "EXCETO", "INTRA"))
                    ]

                for _, row in df_filtrado.iterrows():
                    cat = _padronizar_categoria(row.get("conta", ""))
                    if cat:
                        linhas.append(
                            {
                                "uf": uf,
                                "ano": ano,
                                "categoria": cat,
                                "valor_bi": float(row.get("valor_num", 0.0) or 0.0) / 1e9,
                            }
                        )

        df_base = pd.DataFrame(linhas)

    if df_base.empty:
        print("Nenhum dado encontrado para somar por categoria e estado.")
        return pd.DataFrame(columns=["uf", "categoria", "total_bi", "participacao_uf_pct"])

    # Soma consolidada por estado e categoria
    df_totais = (
        df_base.groupby(["uf", "categoria"], as_index=False)["valor_bi"]
        .sum()
        .rename(columns={"valor_bi": "total_bi"})
    )
    df_totais = df_totais[df_totais["total_bi"] > 0].copy()

    # Calcula participação percentual de cada categoria dentro do estado
    totais_por_uf = df_totais.groupby("uf")["total_bi"].transform("sum")
    df_totais["participacao_uf_pct"] = ((df_totais["total_bi"] / totais_por_uf) * 100).round(2)
    df_totais["total_bi"] = df_totais["total_bi"].round(2)

    estados_exibir = ordem_estados or sorted(df_totais["uf"].unique())

    # Exibição compacta e legível por estado no terminal
    for uf in estados_exibir:
        sub = (
            df_totais[df_totais["uf"] == uf]
            .sort_values(["total_bi", "categoria"], ascending=[False, True])
            .reset_index(drop=True)
        )
        if sub.empty:
            continue

        soma_estado = float(sub["total_bi"].sum())
        print(f"\n=== ESTADO: {uf} | TOTAIS POR CATEGORIA (R$ BI) ===")
        print(f"{'Categoria':<34} {'Total (R$ bi)':>15} {'Part. (%)':>11}")
        print("-" * 62)
        for row in sub.itertuples(index=False):
            cat_curta = (row.categoria[:31] + "...") if len(row.categoria) > 34 else row.categoria
            print(f"{cat_curta:<34} {row.total_bi:>15,.2f} {row.participacao_uf_pct:>10.2f}%")
        print("-" * 62)
        print(f"{'TOTAL GERAL (' + uf + ')':<34} {soma_estado:>15,.2f} {'100.00%':>11}")

    return df_totais.sort_values(["uf", "total_bi"], ascending=[True, False]).reset_index(drop=True)

# Nova função para não duplicar as categorias e exibir totais por categoria

import re
import unicodedata
import pandas as pd


def _normalizar_texto(texto: str) -> str:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", str(texto))
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sem_acento.upper().split())


def filtrar_apenas_funcoes_pai_dca(df_raw: pd.DataFrame, estagio: str = "LIQUIDAD") -> pd.DataFrame:
    """
    Filtra exclusivamente as linhas totalizadoras de Função (2 dígitos, ex.: DF10 ou 10)
    no DCA-Anexo I-E, eliminando subfunções (ex.: DF10.301) para evitar dupla contagem.
    """
    if df_raw.empty:
        return pd.DataFrame(columns=["categoria", "valor_bi"])

    df = df_raw.copy()
    df["cod_norm"] = df.get("cod_conta", "").astype(str).str.strip().str.upper()
    df["conta_norm"] = df.get("conta", "").map(_normalizar_texto)
    df["coluna_norm"] = df.get("coluna", "").map(_normalizar_texto)
    df["valor_num"] = pd.to_numeric(df.get("valor"), errors="coerce").fillna(0.0)

    # 1. Mantém apenas o estágio desejado (Despesas Liquidadas)
    df = df[df["coluna_norm"].str.contains(estagio, na=False)].copy()

    # 2. Mantém apenas contas-pai de Função (ex.: DF04, DF10, 04, 10) e descarta subfunções (DF10.301) e totais gerais
    is_funcao_pai = df["cod_norm"].str.match(r"^(DF|DI)?\d{2}$", na=False)
    nao_total = ~df["conta_norm"].str.startswith(("TOTAL", "EXCETO", "DESPESAS"), na=False)

    df_funcoes = df[is_funcao_pai & nao_total].copy()

    # Extrai o código numérico de 2 dígitos da função (01 a 28) para agrupar Exceto + Intra-Orçamentária corretamente
    df_funcoes["cod_funcao"] = df_funcoes["cod_norm"].str.extract(r"(\d{2})$")[0]
    df_funcoes["nome_limpo"] = (
        df_funcoes["conta"]
        .astype(str)
        .str.replace(r"^\d{2}\s*-\s*", "", regex=True)
        .str.strip()
    )
    df_funcoes["categoria"] = df_funcoes["cod_funcao"] + " - " + df_funcoes["nome_limpo"]

    resultado = (
        df_funcoes.groupby("categoria", as_index=False)["valor_num"]
        .sum()
        .assign(valor_bi=lambda d: (d["valor_num"] / 1e9).round(2))
    )
    return resultado[["categoria", "valor_bi"]]

###############################################################################################################
#Começo dos códigos para o flask
"""
from flask import Flask, render_template, request

app = Flask(__name__)

# Route for the home page
@app.route("/", methods=["GET", "POST"])
def home():
    message = "Waiting for input..."
    
    # This Python code runs when the HTML form is submitted
    if request.method == "POST":
        user_name = request.form.get("username")
        message = f"Python processed your name: {user_name.upper()}!"
        
    # Send the 'message' variable to index.html
    return render_template("index.html", output=message)

if __name__ == "__main__":
    app.run(debug=True)"""



if __name__ == "__main__":
    #import os
    os.system ("cls")
    df_resultado = coletar_dados_completos()
    frames_areas = []
    for uf, id_ente in ESTADOS.items():
        for ano in ANOS:
            frames_areas.append(buscar_investimentos_por_area(session=criar_sessao(), uf=uf, id_ente=id_ente, ano=ano))
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 1400)

    print(formatar_para_exibicao(df_resultado).to_string(index=False))
    df_resultado.to_csv("financas_estaduais_mg_rj_sp_investimentos.csv", index=False)

    session = criar_sessao_siconfi()
    frames = []

    for uf, id_ente in ESTADOS.items():
        df_uf_2023 = buscar_investimentos_por_area(session, uf, id_ente, ano=2023)
        frames.append(df_uf_2023.head(8))  # Top 8 áreas por estado para leitura rápida

    df_consolidado = pd.concat(frames, ignore_index=True)
    exibir_investimentos_categorizados_terminal(df_consolidado)
    #df_resultado = coletar_dados_completos()
    
    df_areas_total = pd.concat(frames_areas, ignore_index=True) if frames_areas else pd.DataFrame()

    exibir_painel_por_estado(
        df_resumo=df_resultado,
        df_areas=df_areas_total,
        ordem_estados=["SP", "MG", "RJ"],
        )

    df_resultado.to_csv("financas_estaduais_mg_rj_sp_investimentos.csv", index=False)
    if not df_areas_total.empty:
        df_areas_total.to_csv("investimentos_por_area_mg_rj_sp.csv", index=False)
    os.system("pause")
    print ("Dados encontrados por categorias e por estado, com TOTAIS ")
    print ()
    os.system("pause")
    os.system ("cls")
    mensagem = "Dados encontrados por categorias e por estado, com TOTAIS"
    largura = len(mensagem) + 4  # 2 espaços de margem interna de cada lado
    print("+" + "-" * largura + "+")
    print("|  " + mensagem + "  |")
    print("+" + "-" * largura + "+")
    exibir_categorias_e_totais_por_estado(
        df_areas=df_areas_total,
        ordem_estados=["SP", "MG", "RJ"],
        )
    os.system("pause")
    os.system("cls")
    print("+" + "-" * largura + "+")
    print("|  " + mensagem + "  |")
    print("+" + "-" * largura + "+")
    df_totais_cat = buscar_e_somar_por_categoria_estado(
            df_existente=df_areas_total,
            ordem_estados=["SP", "MG", "RJ"],
        )



























