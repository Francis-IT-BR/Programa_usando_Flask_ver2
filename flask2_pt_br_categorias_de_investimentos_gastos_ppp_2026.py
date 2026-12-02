from datetime import datetime
import numpy as np
import pandas as pd
from flask import Flask, jsonify, redirect, render_template, request, url_for
import version4_dados_publicos_investimentos_e_ppp as backend_mod

app = Flask(__name__)


CONFIG = {
    "estados": {"SP": 35, "MG": 31, "RJ": 33},
    "anos": [2022, 2023, 2024, 2025, 2026],
    "estagio": "LIQUIDAD",
}


"""CONFIG = {
    "estados": {"SP": 35, "MG": 31, "RJ": 33},
    "anos": [2022, 2023, 2024],
    "estagio": "LIQUIDAD",
}"""

CACHE: dict[str, object] = {
    "painel": pd.DataFrame(),
    "categorias": pd.DataFrame(),
    "gastos_categorias": pd.DataFrame(),
    "invest_categorias": pd.DataFrame(),
    "anos": list(CONFIG["anos"]),
    "updated_at": None,
    "error": None,
}

CACHE["status_2026"] = []
def _carregar_modulo_base():
    if backend_mod is not None:
        return backend_mod
    for nome_mod in (
        "version4_dados_publicos_investimentos_e_ppp",
        "version4_dados_públicos_investimentos_e_ppp",
    ):
        try:
            return __import__(nome_mod)
        except Exception:
            continue
    return None


def _converter_valor_numerico(serie: pd.Series) -> pd.Series:
    if serie is None:
        return pd.Series(dtype="float64")
    limpo = (
        serie.astype(str)
        .str.strip()
        .str.replace("R$", "", regex=False)
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
    )
    num = pd.to_numeric(limpo, errors="coerce")
    direto = pd.to_numeric(serie, errors="coerce")
    return direto.fillna(num).fillna(0.0)


def _para_bilhoes_inteligente(val_bruto: float, nome_coluna: str = "") -> float:
    """
    Evita dupla divisão por 1e9 quando o valor já está em bilhões ou milhões.
    - Valores >= 1e7 costumam estar em unidades de R$: divide por 1e9.
    - Valores entre 1e4 e < 1e7 em colunas 'bi' já estão em milhões/bilhões; se for 'mi', divide por 1e3.
    - Valores pequenos (< 1e4) em colunas de bilhões já vêm em R$ bi.
    """
    v = float(val_bruto or 0.0)
    col_low = nome_coluna.lower()
    if abs(v) >= 1e7:
        return round(v / 1e9, 2)
    if "mi" in col_low and not col_low.endswith("_bi"):
        return round(v / 1e3, 2)
    return round(v, 2)


def buscar_investimentos_por_categoria_api(
    mod,
    sessao,
    estados: dict[str, int],
    anos: list[int],
    estagio: str = "LIQUIDAD",
) -> pd.DataFrame:
    """
    Identifica investimentos e categorias por estado, ano e conta/função no RREO-Anexo 02.
    Se o módulo base expuser função própria de investimentos por categoria, utiliza-a.
    """
    colunas_saida = ["uf", "ano", "categoria", "invest_bi"]
    if mod is None or sessao is None:
        return pd.DataFrame(columns=colunas_saida)

    for nome_fn in (
        "buscar_investimentos_por_categoria_estado",
        "obter_investimentos_por_categoria",
    ):
        if hasattr(mod, nome_fn):
            try:
                df_custom = getattr(mod, nome_fn)(
                    sessao, estados=estados, anos=anos, estagio=estagio
                )
                if isinstance(df_custom, pd.DataFrame) and not df_custom.empty:
                    out = df_custom.copy()
                    if "invest_bi" not in out.columns and "valor_bi" in out.columns:
                        out = out.rename(columns={"valor_bi": "invest_bi"})
                    if all(c in out.columns for c in colunas_saida):
                        out["uf"] = out["uf"].astype(str).str.strip().str.upper()
                        out["ano"] = pd.to_numeric(out["ano"], errors="coerce").fillna(0).astype(int)
                        out["categoria"] = out["categoria"].astype(str).str.strip()
                        out["invest_bi"] = pd.to_numeric(out["invest_bi"], errors="coerce").fillna(0.0).round(2)
                        return out[colunas_saida]
            except Exception:
                pass

    if not hasattr(mod, "obter_df_siconfi"):
        return pd.DataFrame(columns=colunas_saida)

    linhas = []
    for uf, id_ente in estados.items():
        for ano in anos:
            df_rreo = pd.DataFrame()
            try:
                df_rreo = mod.obter_df_siconfi(
                    sessao,
                    "rreo",
                    {
                        "an_exercicio": ano,
                        "no_anexo": "RREO-Anexo 02",
                        "id_ente": id_ente,
                        "nr_periodo": 6,
                        "co_tipo_demonstrativo": "RREO",
                    },
                )
            except Exception:
                df_rreo = pd.DataFrame()

            if df_rreo is not None and not df_rreo.empty:
                df_tmp = df_rreo.copy()
                conta_str = (
                    df_tmp["conta"].astype(str).str.strip()
                    if "conta" in df_tmp.columns
                    else pd.Series("Sem Categoria Informada", index=df_tmp.index)
                )
                coluna_str = (
                    df_tmp["coluna"].astype(str).str.upper()
                    if "coluna" in df_tmp.columns
                    else pd.Series("", index=df_tmp.index)
                )
                val_num = _converter_valor_numerico(df_tmp.get("valor"))

                mask_est = (
                    coluna_str.str.contains(estagio, na=False)
                    if "coluna" in df_tmp.columns
                    else pd.Series(True, index=df_tmp.index)
                )
                # Prioriza contas ligadas a investimento ou funções/subfunções com valor no estágio selecionado
                mask_inv_conta = conta_str.str.contains("INVESTIMENT", case=False, na=False)
                df_f = df_tmp[mask_inv_conta & mask_est].copy()

                # Se houver subfunções ou linhas com código/descrição de função com investimento, mantém todas distintas
                if df_f.empty and not df_tmp[mask_est].empty:
                    df_cand = df_tmp[mask_est].copy()
                    df_cand["val_b"] = val_num.loc[df_cand.index].apply(
                        lambda x: _para_bilhoes_inteligente(x, "valor")
                    )
                    df_cand["categoria"] = conta_str.loc[df_cand.index]
                    df_f = df_cand[
                        df_cand["categoria"].str.contains("INVESTIMENT|INFRA|TRANSP|SAUDE|SAÚDE|EDUCA|HABIT|SANEAM", case=False, na=False)
                        & (df_cand["val_b"] > 0)
                    ].copy()

                if not df_f.empty:
                    df_f["invest_bi"] = val_num.loc[df_f.index].apply(
                        lambda x: _para_bilhoes_inteligente(x, "valor")
                    )
                    df_f["categoria"] = conta_str.loc[df_f.index]
                    agrup = df_f.groupby("categoria", as_index=False)["invest_bi"].sum()
                    for r in agrup.itertuples(index=False):
                        cat_limpa = str(r.categoria).strip()
                        if cat_limpa:
                            linhas.append(
                                {
                                    "uf": str(uf).strip().upper(),
                                    "ano": int(ano),
                                    "categoria": cat_limpa,
                                    "invest_bi": round(float(r.invest_bi), 2),
                                }
                            )

    if not linhas:
        return pd.DataFrame(columns=colunas_saida)

    df_out = pd.DataFrame(linhas, columns=colunas_saida)
    df_out["invest_bi"] = pd.to_numeric(df_out["invest_bi"], errors="coerce").fillna(0.0).round(2)
    return df_out


def buscar_gastos_por_categoria_api(
    mod,
    sessao,
    estados: dict[str, int],
    anos: list[int],
    estagio: str = "LIQUIDAD",
) -> pd.DataFrame:
    """Busca despesas/gastos públicos por categoria (separados de investimentos)."""
    colunas = ["uf", "ano", "categoria", "gastos_bi"]
    if mod is None or sessao is None:
        return pd.DataFrame(columns=colunas)

    linhas = []
    if hasattr(mod, "obter_df_siconfi") and hasattr(mod, "filtrar_apenas_funcoes_pai_dca"):
        for uf, id_ente in estados.items():
            for ano in anos:
                try:
                    df_raw = mod.obter_df_siconfi(
                        sessao,
                        "dca",
                        {"an_exercicio": ano, "no_anexo": "DCA-Anexo I-E", "id_ente": id_ente},
                    )
                except Exception:
                    continue
                df_pai = mod.filtrar_apenas_funcoes_pai_dca(df_raw, estagio=estagio)
                if df_pai is not None and not df_pai.empty:
                    col_val = (
                        "valor_bi"
                        if "valor_bi" in df_pai.columns
                        else ("total_bi" if "total_bi" in df_pai.columns else None)
                    )
                    if col_val is None:
                        continue
                    for r in df_pai.itertuples(index=False):
                        cat = str(getattr(r, "categoria", "")).strip()
                        if not cat or "INVESTIMENT" in cat.upper():
                            continue
                        bruto = float(pd.to_numeric(getattr(r, col_val, 0.0), errors="coerce") or 0.0)
                        val = _para_bilhoes_inteligente(bruto, col_val)
                        linhas.append(
                            {
                                "uf": str(uf).strip().upper(),
                                "ano": int(ano),
                                "categoria": cat,
                                "gastos_bi": val,
                            }
                        )

    if not linhas:
        return pd.DataFrame(columns=colunas)

    df_out = pd.DataFrame(linhas, columns=colunas)
    return df_out.groupby(["uf", "ano", "categoria"], as_index=False)["gastos_bi"].sum().round(2)


def _normalizar_categorias(df_cats: pd.DataFrame) -> pd.DataFrame:
    if df_cats is None or df_cats.empty:
        return pd.DataFrame(columns=["uf", "categoria", "total_bi"])
    out = df_cats.copy()
    if "total_bi" not in out.columns and "valor_bi" in out.columns:
        out = out.rename(columns={"valor_bi": "total_bi"})
    if "uf" in out.columns:
        out["uf"] = out["uf"].astype(str).str.strip().str.upper()
    if "categoria" in out.columns:
        out["categoria"] = out["categoria"].astype(str).str.strip()
    out["total_bi"] = pd.to_numeric(out["total_bi"], errors="coerce").fillna(0.0).round(2)
    return out


def _complementar_gastos_de_fontes(
    df_gastos: pd.DataFrame, df_painel: pd.DataFrame, df_cats: pd.DataFrame, anos_padrao: list[int]
) -> pd.DataFrame:
    colunas = ["uf", "ano", "categoria", "gastos_bi"]
    frames = []

    if df_gastos is not None and not df_gastos.empty:
        g_ok = df_gastos.copy()
        g_ok["uf"] = g_ok["uf"].astype(str).str.strip().str.upper()
        g_ok["ano"] = pd.to_numeric(g_ok["ano"], errors="coerce").fillna(anos_padrao[0]).astype(int)
        g_ok["categoria"] = g_ok["categoria"].astype(str).str.strip()
        g_ok["gastos_bi"] = pd.to_numeric(g_ok["gastos_bi"], errors="coerce").fillna(0.0).round(2)
        g_ok = g_ok[~g_ok["categoria"].str.upper().str.contains("INVESTIMENT", na=False)]
        if not g_ok.empty:
            frames.append(g_ok[colunas])

    if not frames and df_cats is not None and not df_cats.empty:
        c_ok = df_cats.copy()
        c_ok["uf"] = c_ok["uf"].astype(str).str.strip().str.upper()
        c_ok["categoria"] = c_ok["categoria"].astype(str).str.strip()
        c_ok["gastos_bi"] = pd.to_numeric(c_ok["total_bi"], errors="coerce").fillna(0.0).round(2)
        c_ok = c_ok[~c_ok["categoria"].str.upper().str.contains("INVESTIMENT", na=False)]
        if not c_ok.empty:
            ano_ref = int(anos_padrao[0]) if anos_padrao else 2024
            if df_painel is not None and not df_painel.empty and "ano" in df_painel.columns:
                anos_p = pd.to_numeric(df_painel["ano"], errors="coerce").dropna()
                if not anos_p.empty:
                    ano_ref = int(anos_p.max())
            c_ok["ano"] = ano_ref
            frames.append(c_ok[colunas])

    if not frames and df_painel is not None and not df_painel.empty:
        linhas_p = []
        candidatas_desp = [
            ("despesa_total_bi", "Despesa Total"),
            ("despesas_bi", "Despesas Públicas"),
            ("gastos_bi", "Gastos Públicos"),
            ("despesa_corrente_bi", "Despesa Corrente"),
        ]
        for r in df_painel.itertuples(index=False):
            uf_val = str(getattr(r, "uf", "")).strip().upper()
            ano_val = int(
                pd.to_numeric(getattr(r, "ano", anos_padrao[0] if anos_padrao else 2024), errors="coerce")
                or (anos_padrao[0] if anos_padrao else 2024)
            )
            for col_nome, rotulo_cat in candidatas_desp:
                if hasattr(r, col_nome):
                    bruto = float(pd.to_numeric(getattr(r, col_nome, 0.0), errors="coerce") or 0.0)
                    v = _para_bilhoes_inteligente(bruto, col_nome)
                    linhas_p.append({"uf": uf_val, "ano": ano_val, "categoria": rotulo_cat, "gastos_bi": v})
        if linhas_p:
            frames.append(pd.DataFrame(linhas_p, columns=colunas))

    if not frames:
        return pd.DataFrame(columns=colunas)

    comb = pd.concat(frames, ignore_index=True)
    return comb.groupby(["uf", "ano", "categoria"], as_index=False)["gastos_bi"].sum().round(2)


def preparar_planilha_metrica(df: pd.DataFrame, col_valor: str) -> dict:
    if df is None or df.empty or col_valor not in df.columns:
        return {"linhas": [], "itens": [], "media_geral": 0.0, "total_geral": 0.0}

    base = df.copy()
    base["uf"] = base["uf"].astype(str).str.strip().str.upper()
    base["ano"] = pd.to_numeric(base["ano"], errors="coerce").fillna(0).astype(int)
    base["categoria"] = base["categoria"].astype(str).str.strip()
    base[col_valor] = pd.to_numeric(base[col_valor], errors="coerce").fillna(0.0).round(2)

    media_geral = round(float(base[col_valor].mean()), 2) if not base.empty else 0.0
    medias_cat = base.groupby("categoria")[col_valor].mean().to_dict()

    linhas = []
    for r in base.sort_values(["ano", "uf", col_valor], ascending=[True, True, False]).itertuples(index=False):
        val = round(float(getattr(r, col_valor, 0.0)), 2)
        cat = str(getattr(r, "categoria", ""))
        cat_media = round(float(medias_cat.get(cat, media_geral)), 2)
        if cat_media <= 0 or val < 0.5 * cat_media:
            faixa = "abaixo_media"
        elif val <= 1.5 * cat_media:
            faixa = "na_media"
        else:
            faixa = "acima_media"

        linhas.append(
            {
                "uf": str(getattr(r, "uf", "")),
                "ano": int(getattr(r, "ano", 0)),
                "categoria": cat,
                "valor_bi": val,
                "media_cat_bi": cat_media,
                "faixa_media": faixa,
            }
        )

    itens = sorted(base["categoria"].dropna().astype(str).unique().tolist())
    total_geral = round(sum(item["valor_bi"] for item in linhas), 2)
    return {
        "linhas": linhas,
        "itens": itens,
        "media_geral": media_geral,
        "total_geral": total_geral,
    }


def montar_planilha_excel_investimentos(df_inv: pd.DataFrame) -> dict:
    """Planilha estilo Excel de investimentos por estado, ano e categoria."""
    if df_inv is None or df_inv.empty:
        return {"celulas": [], "total_bi": 0.0}

    df = df_inv.copy()
    df["uf"] = df["uf"].astype(str).str.strip().str.upper()
    df["ano"] = pd.to_numeric(df["ano"], errors="coerce").fillna(0).astype(int)
    df["categoria"] = df["categoria"].astype(str).str.strip()
    df["invest_bi"] = pd.to_numeric(df["invest_bi"], errors="coerce").fillna(0.0).round(2)

    agrup = (
        df.groupby(["uf", "ano", "categoria"], as_index=False)["invest_bi"]
        .sum()
        .sort_values(["uf", "ano", "invest_bi"], ascending=[True, True, False])
    )

    celulas = []
    for idx, r in enumerate(agrup.itertuples(index=False), start=1):
        val = round(float(r.invest_bi), 2)
        celulas.append(
            {
                "linha_excel": idx,
                "celula_uf": f"A{idx}",
                "celula_ano": f"B{idx}",
                "celula_categoria": f"C{idx}",
                "celula_valor": f"D{idx}",
                "uf": str(r.uf),
                "ano": int(r.ano),
                "categoria": str(r.categoria),
                "invest_bi": val,
            }
        )

    return {
        "celulas": celulas,
        "total_bi": round(sum(c["invest_bi"] for c in celulas), 2),
    }

def registrar_status_declaracao(
    lista_status: list[dict],
    uf: str,
    ano: int,
    fonte: str,
    qtd_linhas: int,
    erro_msg: str | None = None,
) -> None:
    if erro_msg:
        estado = "Erro na consulta / Pendente"
        detalhe = f"Falha ao consultar {fonte} ({ano}): {erro_msg}"
    elif qtd_linhas > 0:
        if int(ano) == 2026:
            estado = "Parcial / Em curso (2026)"
            detalhe = f"{qtd_linhas} registro(s) encontrado(s) em {fonte} para 2026 (sujeito a fechamento bimestral/anual)."
        else:
            estado = "Disponível"
            detalhe = f"{qtd_linhas} registro(s) encontrado(s) em {fonte} para {ano}."
    else:
        if int(ano) == 2026:
            estado = "Não homologado / Não publicado (2026)"
            detalhe = f"Sem dados homologados ou publicados em {fonte} para {ano} até o momento."
        else:
            estado = "Sem registros"
            detalhe = f"Nenhum registro retornado em {fonte} para {ano}."

    lista_status.append(
        {
            "uf": str(uf).strip().upper(),
            "ano": int(ano),
            "fonte": fonte,
            "estado": estado,
            "detalhe": detalhe,
        }
    )

def atualizar_cache_api() -> None:
    mod = _carregar_modulo_base()
    df_painel = pd.DataFrame()
    df_cats = pd.DataFrame(columns=["uf", "categoria", "total_bi"])
    df_gastos_cats = pd.DataFrame(columns=["uf", "ano", "categoria", "gastos_bi"])
    df_inv_cats = pd.DataFrame(columns=["uf", "ano", "categoria", "invest_bi"])

    try:
        if mod is not None:
            sessao = mod.criar_sessao() if hasattr(mod, "criar_sessao") else None
            if hasattr(mod, "coletar_dados_completos"):
                res_painel = mod.coletar_dados_completos()
                if isinstance(res_painel, pd.DataFrame):
                    df_painel = res_painel

            if sessao is not None and hasattr(mod, "buscar_e_somar_por_categoria_estado"):
                res_cats = mod.buscar_e_somar_por_categoria_estado(
                    session=sessao,
                    estados=CONFIG["estados"],
                    anos=CONFIG["anos"],
                    estagio=CONFIG["estagio"],
                    ordem_estados=list(CONFIG["estados"].keys()),
                )
                if isinstance(res_cats, pd.DataFrame):
                    df_cats = _normalizar_categorias(res_cats)

            if sessao is not None:
                df_gastos_cats = buscar_gastos_por_categoria_api(
                    mod=mod,
                    sessao=sessao,
                    estados=CONFIG["estados"],
                    anos=CONFIG["anos"],
                    estagio=CONFIG["estagio"],
                )
                df_inv_cats = buscar_investimentos_por_categoria_api(
                    mod=mod,
                    sessao=sessao,
                    estados=CONFIG["estados"],
                    anos=CONFIG["anos"],
                    estagio=CONFIG["estagio"],
                )

        if df_inv_cats.empty and not df_painel.empty and "investimentos_bi" in df_painel.columns:
            linhas_fallback = []
            for r in df_painel.itertuples(index=False):
                bruto = float(pd.to_numeric(getattr(r, "investimentos_bi", 0.0), errors="coerce") or 0.0)
                val_inv = _para_bilhoes_inteligente(bruto, "investimentos_bi")
                uf_val = str(getattr(r, "uf", "")).strip().upper()
                ano_val = int(
                    pd.to_numeric(getattr(r, "ano", CONFIG["anos"][0]), errors="coerce")
                    or CONFIG["anos"][0]
                )
                linhas_fallback.append(
                    {
                        "uf": uf_val,
                        "ano": ano_val,
                        "categoria": f"Investimento Estadual ({uf_val} · {ano_val})",
                        "invest_bi": val_inv,
                    }
                )
            df_inv_cats = pd.DataFrame(linhas_fallback)

        df_gastos_cats = _complementar_gastos_de_fontes(
            df_gastos_cats, df_painel, df_cats, list(CONFIG["anos"])
        )

        CACHE["painel"] = df_painel
        CACHE["categorias"] = df_cats
        CACHE["gastos_categorias"] = df_gastos_cats
        CACHE["invest_categorias"] = df_inv_cats
        CACHE["anos"] = list(CONFIG["anos"])
        CACHE["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        CACHE["error"] = None
    except Exception as exc:
        CACHE["painel"] = df_painel
        CACHE["categorias"] = df_cats
        CACHE["gastos_categorias"] = df_gastos_cats
        CACHE["invest_categorias"] = df_inv_cats
        CACHE["error"] = str(exc)
#def atualizar_cache_api() -> None:
    status_2026: list[dict] = []

    # Exemplo ao consultar uma fonte (ex.: RREO ou DCA) por uf e ano:
    for uf, id_ente in CONFIG["estados"].items():
        for ano in CONFIG["anos"]:
            try:
                # ... sua consulta existente aqui, gerando por exemplo `df_consulta` ...
                qtd = len(df_consulta) if df_consulta is not None else 0
                registrar_status_declaracao(
                    status_2026,
                    uf,
                    int(ano),
                    "Siconfi",
                    qtd,
                    None,
                )
            except Exception as exc:
                registrar_status_declaracao(
                    status_2026,
                    uf,
                    int(ano),
                    "Siconfi",
                    0,
                    str(exc),
                )

    CACHE["status_2026"] = status_2026

def montar_pivot_categorias(df_cats: pd.DataFrame, ordem_uf: list[str]) -> list[dict]:
    if df_cats is None or df_cats.empty:
        return []
    piv = df_cats.pivot_table(
        index="categoria", columns="uf", values="total_bi", aggfunc="sum", fill_value=0.0
    )
    for uf in ordem_uf:
        if uf not in piv.columns:
            piv[uf] = 0.0
    piv = piv[ordem_uf].copy()
    piv["TOTAL_EIXO"] = piv.sum(axis=1)
    piv = piv.sort_values("TOTAL_EIXO", ascending=False).round(2).reset_index()
    return piv.to_dict(orient="records")


def _construir_estado(uf_filtro: str, ano_filtro: str) -> dict:
    if CACHE.get("updated_at") is None and CACHE.get("error") is None:
        atualizar_cache_api()

    df_painel = CACHE["painel"].copy() if isinstance(CACHE.get("painel"), pd.DataFrame) else pd.DataFrame()
    df_cats = _normalizar_categorias(
        CACHE["categorias"].copy() if isinstance(CACHE.get("categorias"), pd.DataFrame) else pd.DataFrame()
    )
    df_gastos = (
        CACHE["gastos_categorias"].copy()
        if isinstance(CACHE.get("gastos_categorias"), pd.DataFrame)
        else pd.DataFrame(columns=["uf", "ano", "categoria", "gastos_bi"])
    )
    df_inv = (
        CACHE["invest_categorias"].copy()
        if isinstance(CACHE.get("invest_categorias"), pd.DataFrame)
        else pd.DataFrame(columns=["uf", "ano", "categoria", "invest_bi"])
    )

    anos_lista = CACHE.get("anos") or list(CONFIG["anos"])
    periodo_label = f"{min(anos_lista)}–{max(anos_lista)} ({', '.join(str(a) for a in anos_lista)})"

    if uf_filtro != "ALL":
        if not df_painel.empty and "uf" in df_painel.columns:
            df_painel = df_painel[df_painel["uf"].astype(str).str.strip().str.upper() == uf_filtro]
        if not df_cats.empty and "uf" in df_cats.columns:
            df_cats = df_cats[df_cats["uf"].astype(str).str.strip().str.upper() == uf_filtro]
        if not df_gastos.empty and "uf" in df_gastos.columns:
            df_gastos = df_gastos[df_gastos["uf"].astype(str).str.strip().str.upper() == uf_filtro]
        if not df_inv.empty and "uf" in df_inv.columns:
            df_inv = df_inv[df_inv["uf"].astype(str).str.strip().str.upper() == uf_filtro]

    ano_int = int(ano_filtro) if str(ano_filtro).isdigit() else None
    if ano_int is not None:
        if not df_painel.empty and "ano" in df_painel.columns:
            df_painel = df_painel[pd.to_numeric(df_painel["ano"], errors="coerce") == ano_int]
        if not df_gastos.empty and "ano" in df_gastos.columns:
            df_gastos = df_gastos[pd.to_numeric(df_gastos["ano"], errors="coerce") == ano_int]
        if not df_inv.empty and "ano" in df_inv.columns:
            df_inv = df_inv[pd.to_numeric(df_inv["ano"], errors="coerce") == ano_int]

    ordem_uf = [uf_filtro] if uf_filtro != "ALL" else list(CONFIG["estados"].keys())
    pivot_rows = montar_pivot_categorias(df_cats, ordem_uf)
    pivot_total_eixo = round(sum(float(r.get("TOTAL_EIXO", 0.0) or 0.0) for r in pivot_rows), 2)
    pivot_totais_uf = {
        uf: round(sum(float(r.get(uf, 0.0) or 0.0) for r in pivot_rows), 2) for uf in ordem_uf
    }

    invest_planilha = preparar_planilha_metrica(df_inv, "invest_bi")
    gastos_planilha = preparar_planilha_metrica(df_gastos, "gastos_bi")
    excel_investimentos = montar_planilha_excel_investimentos(df_inv)

    painel_cols = list(df_painel.columns) if not df_painel.empty else []
    painel_rows = []
    painel_totais = {}
    if not df_painel.empty:
        df_p = df_painel.copy()
        for c in df_p.columns:
            if c not in ("uf", "ano"):
                serie_num = pd.to_numeric(df_p[c], errors="coerce")
                painel_totais[c] = round(float(serie_num.fillna(0.0).sum()), 2)
                df_p[c] = serie_num.round(2)
        painel_rows = df_p.replace({np.nan: None}).to_dict(orient="records")
    status_2026 = [
        item for item in (CACHE.get("status_2026") or [])
        if (ano_int is None and item.get("ano") == 2026) or (ano_int is not None and item.get("ano") == ano_int)
    ]

    aviso_2026 = None
    if ano_filtro == "2026" or (ano_filtro == "ALL" and 2026 in anos_lista):
        pendentes = [s for s in status_2026 if "Não homologado" in s.get("estado", "") or "Erro" in s.get("estado", "")]
        if pendentes:
            aviso_2026 = (
                "Atenção (2026): alguns demonstrativos de 2026 ainda não constam como homologados ou "
                "encerrados na consulta do Siconfi; as linhas disponíveis refletem apenas o que já foi publicado.")
        
    return {
        "uf_filtro": uf_filtro,
        "ano_filtro": ano_filtro,
        "anos_disponiveis": anos_lista,
        "ordem_uf": ordem_uf,
        "periodo_label": periodo_label,
        "painel_cols": painel_cols,
        "painel_rows": painel_rows,
        "painel_totais": painel_totais,
        "pivot_rows": pivot_rows,
        "pivot_total_eixo": pivot_total_eixo,
        "pivot_totais_uf": pivot_totais_uf,
        "invest_planilha": invest_planilha,
        "gastos_planilha": gastos_planilha,
        "excel_investimentos": excel_investimentos,
        "updated_at": CACHE["updated_at"],
        "error": CACHE["error"],
    }


@app.route("/")
def index():
    uf_filtro = request.args.get("uf", "ALL").upper()
    if uf_filtro not in {"ALL", "SP", "MG", "RJ"}:
        uf_filtro = "ALL"
    ano_filtro = request.args.get("ano", "ALL")
    return render_template("index.html", **_construir_estado(uf_filtro, ano_filtro))


@app.route("/api/dados")
def api_dados():
    uf_filtro = request.args.get("uf", "ALL").upper()
    if uf_filtro not in {"ALL", "SP", "MG", "RJ"}:
        uf_filtro = "ALL"
    ano_filtro = request.args.get("ano", "ALL")
    return jsonify(_construir_estado(uf_filtro, ano_filtro))


@app.route("/refresh", methods=["POST"])
def refresh():
    atualizar_cache_api()
    return redirect(
        url_for(
            "index",
            uf=request.form.get("uf", "ALL"),
            ano=request.form.get("ano", "ALL"),
        )
    )

def formatar_ptbr(valor: float, decimais: int = 2) -> str:
    numero = float(valor or 0.0)
    texto = f"{numero:,.{decimais}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")

def descrever_valor_bi(valor_bi: float) -> dict:
    bi = float(valor_bi or 0.0)
    mi = bi * 1_000.0
    reais = bi * 1_000_000_000.0
    return {
        "bi_fmt": formatar_ptbr(bi, 2),
        "mi_fmt": formatar_ptbr(mi, 2),
        "reais_fmt": formatar_ptbr(reais, 2),
    }
@app.template_filter("ptbr")
def filtro_ptbr(valor, decimais: int = 2) -> str:
    return formatar_ptbr(valor, decimais)

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)