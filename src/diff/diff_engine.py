import pandas as pd

def diff_data(df_old, df_new, dim_col, measure_col):
    df_old = df_old.copy()
    df_new = df_new.copy()

    df_old[measure_col] = pd.to_numeric(df_old[measure_col], errors="coerce")
    df_new[measure_col] = pd.to_numeric(df_new[measure_col], errors="coerce")

    df = df_new.merge(df_old, on=dim_col, how="outer", suffixes=("_novo", "_antigo"))

    df["delta"] = df[f"{measure_col}_novo"] - df[f"{measure_col}_antigo"]
    df["pct"] = (df["delta"] / df[f"{measure_col}_antigo"]) * 100

    frases = []
    for _, r in df.iterrows():
        nome = r[dim_col]
        a = r[f"{measure_col}_antigo"]
        n = r[f"{measure_col}_novo"]
        d = r["delta"]
        p = r["pct"]

        if pd.isna(a) and not pd.isna(n):
            frases.append(f"O comitê '{nome}' apareceu com {n:.0f} membros.")
        elif not pd.isna(a) and pd.isna(n):
            frases.append(f"O comitê '{nome}' deixou de existir (antes {a:.0f} membros).")
        elif d == 0 or pd.isna(d):
            frases.append(f"O comitê '{nome}' permaneceu com {n:.0f} membros.")
        else:
            sinal = "aumentou" if d > 0 else "diminuiu"
            pct = f"{p:.1f}%" if not pd.isna(p) else "N/A"
            frases.append(
                f"O comitê '{nome}' {sinal} de {a:.0f} para {n:.0f} membros ({d:+.0f} / {pct})."
            )

    return frases
