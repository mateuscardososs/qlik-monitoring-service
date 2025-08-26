from datetime import datetime

def kpi_update_message(app_nome: str, kpi_nome: str, kpi_valor) -> str:
    agora = datetime.now().strftime("%d/%m/%Y %H:%M")
    return (
        f"[Atualização {app_nome}] {agora}\n"
        f"• {kpi_nome}: {kpi_valor}\n"
        f"— Enviado automaticamente."
    )
