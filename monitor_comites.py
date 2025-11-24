from qlik_engine import extract_hypercube
from diff_engine import diff_data
import pandas as pd
from pathlib import Path

APP_ID = "REMOVIDO_QLIK_APP_ID"
OBJ_COMITES = "a43ff647-3747-4d80-b01b-0c5fbc4aa685"

OLD = Path("comites_old.csv")
NEW = Path("comites_new.csv")

print("📥 Extraindo dados do Qlik...")
df_new = extract_hypercube(APP_ID, OBJ_COMITES)

df_new.to_csv(NEW, index=False)

if OLD.exists():
    print("📊 Comparando com snapshot anterior...")
    df_old = pd.read_csv(OLD)
    frases = diff_data(df_old, df_new, "Comitê", "Quantidade")

    print("\n=== DIFF ===")
    for f in frases:
        print("-", f)

    # salvar novo como antigo
    df_new.to_csv(OLD, index=False)

else:
    print("📌 Não existe snapshot anterior. Criando agora.")
    df_new.to_csv(OLD, index=False)

print("\n✔️ Finalizado.")
