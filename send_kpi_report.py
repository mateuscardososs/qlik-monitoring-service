import os
import sys
import traceback
from datetime import datetime

# >>> ADICIONE ESTA LINHA PARA CORRIGIR OS IMPORTS <<<
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import smtplib

from dotenv import load_dotenv

from src.configs.settings import Settings
from src.qlik.engine_client import QlikEngineClient



# ------------------------------
# CONFIGURAÇÃO DO APP / OBJETOS
# ------------------------------

APP_ID = "7a96ca30-4348-4a79-8ec3-1aef1a5881f8"

# KPIs da aba (jXADf, pBRbQJ, adJGEL, jYnHvjE, CRHRpf, JemSah, PrUZH, hxERQJ, KxGmq, qLbHzC, eVeUJ)
KPI_IDS = [
    "jXADf",
    "pBRbQJ",
    "adJGEL",
    "jYnHvjE",
    "CRHRpf",
    "JemSah",
    "PrUZH",
    "hxERQJ",
    "KxGmq",
    "qLbHzC",
    "eVeUJ",
]

# ChildObject extra que você pediu
EXTRA_OBJECT_IDS = [
    "a56beb3e-397b-4331-a26c-11342dcd1c3d",
]


# ------------------------------
# LEITURA DAS VARIÁVEIS SMTP
# ------------------------------

def carregar_config_smtp():
    SMTP_HOST = os.getenv("SMTP_HOST")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    # Aceita tanto SMTP_USERNAME quanto SMTP_USER
    SMTP_USER = os.getenv("SMTP_USERNAME") or os.getenv("SMTP_USER")
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")
    EMAIL_FROM = os.getenv("EMAIL_FROM_ADDRESS")

    EMAIL_TO = os.getenv("EMAIL_TO")
    if EMAIL_TO:
        EMAIL_TO = [e.strip() for e in EMAIL_TO.split(",") if e.strip()]
    else:
        EMAIL_TO = []

    if not SMTP_HOST or not SMTP_USER or not SMTP_PASSWORD or not EMAIL_TO:
        raise RuntimeError(
            "Config SMTP incompleta. Verifique SMTP_HOST, SMTP_USERNAME, "
            "SMTP_PASSWORD, EMAIL_FROM_ADDRESS e EMAIL_TO no .env."
        )

    return {
        "host": SMTP_HOST,
        "port": SMTP_PORT,
        "use_tls": SMTP_USE_TLS,
        "user": SMTP_USER,
        "password": SMTP_PASSWORD,
        "email_from": EMAIL_FROM or SMTP_USER,
        "email_to": EMAIL_TO,
    }


# ------------------------------
# EXTRAÇÃO DE KPIs NO QLIK
# ------------------------------

def extrair_kpis(engine: QlikEngineClient):
    kpi_results = []
    erros = []

    all_ids = KPI_IDS + EXTRA_OBJECT_IDS

    print(">> Extraindo KPIs...")
    for oid in all_ids:
        try:
            info = engine.get_kpi_info(oid)
            kpi_results.append(info)
        except Exception as e:
            erros.append((oid, str(e)))

    print(f">> KPIs OK: {len(kpi_results)}  |  Erros: {len(erros)}")
    return kpi_results, erros


# ------------------------------
# GERAÇÃO DO HTML DO RELATÓRIO
# ------------------------------

def gerar_html_relatorio(kpis, erros):
    data_str = datetime.now().strftime("%d/%m/%Y %H:%M")

    linhas_kpi = []
    for info in kpis:
        oid = info.get("id", "")
        titulo = info.get("title") or "(KPI sem título)"
        expr = info.get("expression", "")
        valor = info.get("value", "")

        linhas_kpi.append(
            f"""
            <tr>
                <td style="padding:4px 8px; border:1px solid #ddd;">{oid}</td>
                <td style="padding:4px 8px; border:1px solid #ddd;">{titulo}</td>
                <td style="padding:4px 8px; border:1px solid #ddd; font-family:monospace;">{expr}</td>
                <td style="padding:4px 8px; border:1px solid #ddd; text-align:right;">{valor}</td>
            </tr>
            """
        )

    if not linhas_kpi:
        linhas_kpi.append(
            """
            <tr>
                <td colspan="4" style="padding:8px; border:1px solid #ddd; text-align:center;">
                    Nenhum KPI foi retornado.
                </td>
            </tr>
            """
        )

    erros_html = ""
    if erros:
        linhas_erro = []
        for oid, msg in erros:
            linhas_erro.append(f"<li><strong>{oid}</strong>: {msg}</li>")
        erros_html = f"""
        <h3 style="color:#c0392b;margin-top:24px;">Erros na extração</h3>
        <ul>
            {''.join(linhas_erro)}
        </ul>
        """

    html = f"""
    <html>
    <head>
        <meta charset="utf-8" />
    </head>
    <body style="font-family:Arial, Helvetica, sans-serif; font-size:14px; color:#333;">
        <h2>Relatório de KPIs - Qlik Sense</h2>
        <p>App ID: <code>{APP_ID}</code></p>
        <p>Gerado em: {data_str}</p>

        <table style="border-collapse:collapse; width:100%; margin-top:16px;">
            <thead>
                <tr style="background:#f0f0f0;">
                    <th style="padding:4px 8px; border:1px solid #ddd;">Objeto</th>
                    <th style="padding:4px 8px; border:1px solid #ddd;">Título</th>
                    <th style="padding:4px 8px; border:1px solid #ddd;">Expressão</th>
                    <th style="padding:4px 8px; border:1px solid #ddd;">Valor</th>
                </tr>
            </thead>
            <tbody>
                {''.join(linhas_kpi)}
            </tbody>
        </table>

        {erros_html}

        <p style="margin-top:32px; font-size:12px; color:#777;">
            Este e-mail foi gerado automaticamente pelo script <code>send_kpi_report.py</code>.
        </p>
    </body>
    </html>
    """
    return html


# ------------------------------
# ENVIO DE E-MAIL
# ------------------------------

def enviar_email(html_body: str, assunto: str):
    cfg = carregar_config_smtp()

    msg = MIMEMultipart("alternative")
    msg["Subject"] = assunto
    msg["From"] = cfg["email_from"]
    msg["To"] = ", ".join(cfg["email_to"])

    part_html = MIMEText(html_body, "html", "utf-8")
    msg.attach(part_html)

    print(">> Enviando e-mail...")

    with smtplib.SMTP(cfg["host"], cfg["port"]) as server:
        if cfg["use_tls"]:
            server.starttls()
        server.login(cfg["user"], cfg["password"])
        server.sendmail(cfg["email_from"], cfg["email_to"], msg.as_string())


# ------------------------------
# MAIN
# ------------------------------

def main():
    # Carrega o .env
    load_dotenv()

    settings = Settings()
    engine: QlikEngineClient | None = None

    try:
        print(f">> Abrindo app {APP_ID}...")
        engine = QlikEngineClient(settings)
        engine.open_doc(APP_ID)


        kpis, erros = extrair_kpis(engine)

        html = gerar_html_relatorio(kpis, erros)
        assunto = f"[Qlik] Relatório de KPIs - {datetime.now().strftime('%d/%m/%Y %H:%M')}"

        enviar_email(html, assunto)

    except Exception as e:
        print("❌ Erro ao executar o script:")
        print(e)
        traceback.print_exc()
        sys.exit(1)

    finally:
        if engine is not None:
            try:
                engine.close()
                print("✔ Conexão com Qlik encerrada.")
            except Exception:
                pass


if __name__ == "__main__":
    main()
