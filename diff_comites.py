import pandas as pd

# -----------------------------------------
# CONFIGURAÇÃO – AJUSTE OS NOMES DOS ARQUIVOS
# -----------------------------------------
ARQUIVO_ANTIGO = "dados_a43ff647-3747-4d80-b01b-0c5fbc4aa685_old.csv"
ARQUIVO_NOVO   = "dados_a43ff647-3747-4d80-b01b-0c5fbc4aa685_new.csv"

DIM_COL = "Comitê"       # nome da dimensão no CSV
MEASURE_COL = "Quantidade"  # nome da medida no CSV

# -----------------------------------------
# 1. Carregar snapshots
# -----------------------------------------
df_old = pd.read_csv(ARQUIVO_ANTIGO)
df_new = pd.read_csv(ARQUIVO_NOVO)

# Garantir tipo numérico na medida
df_old[MEASURE_COL] = pd.to_numeric(df_old[MEASURE_COL], errors="coerce")
df_new[MEASURE_COL] = pd.to_numeric(df_new[MEASURE_COL], errors="coerce")

# -----------------------------------------
# 2. Fazer merge por dimensão (Comitê)
# -----------------------------------------
df_merged = df_new.merge(
    df_old,
    on=DIM_COL,
    how="outer",
    suffixes=("_novo", "_antigo")
)

# -----------------------------------------
# 3. Calcular diferenças
# -----------------------------------------
df_merged["delta_abs"] = df_merged[f"{MEASURE_COL}_novo"] - df_merged[f"{MEASURE_COL}_antigo"]
df_merged["delta_pct"] = (
    df_merged["delta_abs"] / df_merged[f"{MEASURE_COL}_antigo"]
).replace([float("inf"), -float("inf")], None) * 100

# -----------------------------------------
# 4. Gerar frases simples em português
# -----------------------------------------
resumos = []

for _, row in df_merged.iterrows():
    nome = row[DIM_COL]
    antigo = row[f"{MEASURE_COL}_antigo"]
    novo = row[f"{MEASURE_COL}_novo"]
    delta = row["delta_abs"]
    pct = row["delta_pct"]

    # Casos diferentes: novo, removido, alterado, sem mudança
    if pd.isna(antigo) and not pd.isna(novo):
        frase = f"O comitê '{nome}' passou a existir com quantidade {novo:.0f}."
    elif not pd.isna(antigo) and pd.isna(novo):
        frase = f"O comitê '{nome}' deixou de aparecer (antes tinha {antigo:.0f} membros)."
    elif pd.isna(antigo) and pd.isna(novo):
        continue
    else:
        if delta == 0 or pd.isna(delta):
            frase = f"O comitê '{nome}' permaneceu com {novo:.0f} membros."
        else:
            sinal = "aumentou" if delta > 0 else "diminuiu"
            pct_str = f"{pct:.1f}%" if pct is not None and not pd.isna(pct) else "N/A"
            frase = (
                f"O comitê '{nome}' {sinal} de {antigo:.0f} para {novo:.0f} membros "
                f"({delta:+.0f} / {pct_str})."
            )

    resumos.append(frase)

# -----------------------------------------
# 5. Mostrar resumo final / mandar para o Gemini depois
# -----------------------------------------
print("\n=== RESUMO DAS MUDANÇAS ===\n")
for frase in resumos[:50]:  # limita se tiver muita linha
    print("- " + frase)

# Aqui no futuro você pega '\n'.join(resumos) e manda como contexto pro Gemini
