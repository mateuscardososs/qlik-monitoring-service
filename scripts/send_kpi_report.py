import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import smtplib

from dotenv import load_dotenv

from src.configs.settings import Settings
from src.qlik.engine_client import QlikEngineClient



# ------------------------------
# CONFIGURAÇÃO DO APP / OBJETOS
# ------------------------------

APP_ID = "df28a765-11c3-4fa0-9e3b-4e113d3e6036"

# KPIs da aba (jXADf, pBRbQJ, adJGEL, jYnHvjE, CRHRpf, JemSah, PrUZH, hxERQJ, KxGmq, qLbHzC, eVeUJ)
KPI_IDS = [
    "tSdKUz",
    "ntGhDg",
    "HzWrku",
    "PjnTH",
    "HrVUjM",
    "qXwDzF",
]

# ChildObject extra que você pediu
EXTRA_OBJECT_IDS = [
    "DHWwjUc",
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

def _guess_expression_from_layout(layout: dict) -> str | None:
    """Tenta extrair a expressão do layout do objeto."""
    hyper = layout.get("qHyperCube") or {}
    measure_info = hyper.get("qMeasureInfo") or []
    if measure_info:
        info = measure_info[0] or {}
        # qDef pode aparecer em alguns tipos de objeto; qLibraryId indica medida de biblioteca.
        if info.get("qDef"):
            return info.get("qDef")
        if info.get("qLibraryId"):
            return f"library:{info.get('qLibraryId')}"
    # Algumas definições ficam em qLayoutExclude
    layout_exclude = layout.get("qLayoutExclude") or {}
    hyper_exclude = layout_exclude.get("qHyperCubeDef") or {}
    measures = hyper_exclude.get("qMeasures") or []
    if measures:
        measure = measures[0] or {}
        qdef = measure.get("qDef") or {}
        if isinstance(qdef, dict) and qdef.get("qDef"):
            return qdef["qDef"]
    return None


def extrair_kpis(engine: QlikEngineClient):
    kpi_results = []
    erros = []

    all_ids = KPI_IDS + EXTRA_OBJECT_IDS
    meta_index = {obj.get("id"): obj for obj in engine.list_kpi_objects(APP_ID)}

    print(">> Extraindo KPIs...")
    for oid in all_ids:
        try:
            layout = engine.get_object_layout(oid)
            value_data = engine.get_kpi_value(oid)
            meta = meta_index.get(oid) or {}

            titulo = meta.get("title") or (layout.get("qMeta") or {}).get("title") or layout.get("title")
            expr = meta.get("definition") or _guess_expression_from_layout(layout) or ""

            valor = value_data.get("qText")
            if valor is None and value_data.get("qNum") is not None:
                valor = value_data["qNum"]

            kpi_results.append(
                {
                    "id": oid,
                    "title": titulo or "(KPI sem título)",
                    "expression": expr,
                    "value": valor,
                    "raw_value": value_data,
                }
            )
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
                print(">> Conexao com Qlik encerrada.")
            except Exception:
                pass


if __name__ == "__main__":
    main()
