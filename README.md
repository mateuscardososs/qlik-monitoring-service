# Monitor QVF WhatsApp

Pipeline em Python 3.11+ que monitora arquivos `.qvf`, calcula diffs estruturados e envia resumos via WhatsApp Cloud API (texto gerado pelo Gemini). Dois servicos:
- **Scanner (`src/qlik/scanner.py`)**: varre o diretorio de QVF, persiste hash/snapshot em SQLite e chama o webhook.
- **Webhook (`src/api/webhook.py`)**: valida token, chama Gemini e entrega via WhatsApp (template/text) e e-mail (SMTP).

## Requisitos
- Python 3.11 ou 3.12
- pip + virtualenv
- Dependencias em `requirements.txt`

```bash
python -m venv .venv
.venv/Scripts/activate      # Windows
source .venv/bin/activate   # Linux/macOS
pip install -r requirements.txt
```

## Configuracao (.env)
Crie `.env` na raiz:
```
DATABASE_URL=sqlite:///./app.db
QVF_DIR=\\serra14\Qlik_shared\Apps
WEBHOOK_URL=http://127.0.0.1:8001/enviar
SCANNER_TOKEN=defina-um-token-seguro
WATCH_MODE=polling
LOG_FORMAT=json
DEFAULT_MIN_PERMISSION=nivel1
HTTP_TIMEOUT=45
GEMINI_API_KEY=SEU_TOKEN_GEMINI
GEMINI_MODEL=gemini-1.5-flash
META_API_BASE=https://graph.facebook.com
META_API_VERSION=v21.0
META_PERMANENT_TOKEN=SEU_TOKEN_META
META_PHONE_NUMBER_ID=1234567890
WHATSAPP_TEMPLATE_NAME=qvf_update
WHATSAPP_TEMPLATE_LANG=pt_BR
DESTINATION_PHONE=+5581999990012
# Qlik Engine API (QIX)
QLIK_HOST=qlik.example.local
QLIK_PORT=4747
QLIK_XRFKEY=ABCDEFG123456789
QLIK_USER_DIRECTORY=TRF5
QLIK_USER_ID=REMOVIDO_QLIK_USER_ID
QLIK_CLIENT_CERT=certificados/client.pem
QLIK_CLIENT_KEY=certificados/client_key.pem
QLIK_ROOT_CERT=certificados/root.pem
QLIK_VERIFY_CERT=false
```
Use o mesmo `SCANNER_TOKEN` no scanner e no webhook.

## Execucao local (PYTHONPATH=./src)
- Varredura unica: `PYTHONPATH=./src python -m qlik.scanner`
- Watcher continuo: `PYTHONPATH=./src python -m qlik.watch`
- Webhook FastAPI: `PYTHONPATH=./src uvicorn api.webhook:app --host 0.0.0.0 --port 8001`

Scripts uteis:
- `PYTHONPATH=./src python -m utils.init_db`
- `PYTHONPATH=./src python -m api.manage_permissions --panel-file Vendas.qvf --phone +5581999990012 --permission admin`
- `PYTHONPATH=./src python -m qlik.tools.make_test_qvf --name Demo.qvf --update`
- `PYTHONPATH=./src python -m mail_utils.send_email_only --to seu@email`

## Docker
`docker-compose up --build` monta `QVF_HOST_PATH` em `/app/qvf` e usa volume `sqlite_data`. Ajuste `.env` para `QVF_DIR=/app/qvf` dentro do container. Dockerfiles ja exportam `PYTHONPATH=/app/src`.

## Migrações
- Alembic em `alembic/` (env.py usa `DATABASE_URL` do `.env`).
- `alembic upgrade head` / `alembic revision -m "msg"`.

## Testes
`PYTHONPATH=./src pytest`
Cobertura: `compute_diff`, `extract_qvf_snapshot`, `check_one_qvf`, `Repo.get_authorized_phones`.

## Fluxo resumido
1. Scanner calcula SHA256/snapshot e diffs.
2. Quando altera, monta payload com contatos autorizados e chama webhook com Bearer.
3. Webhook gera resumo no Gemini, envia WhatsApp (template/text) e e-mail (se SMTP configurado).
