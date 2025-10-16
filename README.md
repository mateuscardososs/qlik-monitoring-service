# Monitor QVF WhatsApp

Pipeline em Python 3.11+ que monitora arquivos `.qvf` do Qlik, calcula diffs estruturados e dispara resumos executivos via WhatsApp Cloud API (texto gerado pelo Gemini). O projeto é dividido em dois serviços:

- **Scanner (`app/main.py`)** – observa o diretório de QVF, persiste hashes/snapshots em SQLite e chama o webhook sempre que detectar alterações relevantes.
- **Webhook (`webhook_gemini_whatsapp.py`)** – valida o payload, gera o resumo com o Gemini (HTTP oficial) e envia a mensagem pela Cloud API.

## Requisitos
- Python 3.11 ou 3.12
- Pip + virtualenv
- Dependências listadas em `requirements.txt`

```bash
python -m venv .venv
.venv/ Scripts/activate  # Windows
# ou
source .venv/bin/activate # Linux/macOS
pip install -r requirements.txt
```

## Configuração (.env)
Crie um arquivo `.env` na raiz com UTF-8. Exemplo mínimo:

```
# Banco e diretórios
DATABASE_URL=sqlite:///./app.db
QVF_DIR=\\serra14\Qlik_shared\Apps
WEBHOOK_URL=http://127.0.0.1:8001/enviar
SCANNER_TOKEN=defina-um-token-seguro
WATCH_MODE=polling        # ou watchdog, se watchdog estiver disponível
LOG_FORMAT=json           # ou plain

# Scanner
DEFAULT_MIN_PERMISSION=nivel1
HTTP_TIMEOUT=45

# Gemini
GEMINI_API_KEY=SEU_TOKEN_GEMINI
GEMINI_MODEL=gemini-1.5-flash

# WhatsApp Cloud API (opcional para envio real)
META_API_BASE=https://graph.facebook.com
META_API_VERSION=v21.0
META_PERMANENT_TOKEN=SEU_TOKEN_META
META_PHONE_NUMBER_ID=1234567890
WHATSAPP_TEMPLATE_NAME=qvf_update
WHATSAPP_TEMPLATE_LANG=pt_BR
DESTINATION_PHONE=+5581999990012
```

> **Importante:** `SCANNER_TOKEN` é obrigatório e deve ser compartilhado com o webhook. O scanner envia o payload usando `Authorization: Bearer <SCANNER_TOKEN>` e o webhook rejeita solicitações sem esse token.

## Montagem da pasta "Serra14"
Os QVF ficam na pasta compartilhada `\\serra14\Qlik_shared\Apps`. Escolha uma das abordagens:

1. **Host Windows (recomendado):**
   1. Mapeie a share para uma letra (ex.: `Z:`).
   2. Ajuste `.env`:
      ```
      QVF_DIR=Z:\
      QVF_HOST_PATH=Z:\
      ```
   3. O `docker-compose.yml` usa `QVF_HOST_PATH` para montar a pasta em `/app/qvf` dentro dos containers.

2. **Host Linux:**
   1. Monte a share via CIFS:
      ```bash
      sudo mkdir -p /mnt/serra14
      sudo mount -t cifs \\serra14\Qlik_shared\Apps /mnt/serra14 \
        -o username=<usuario>,password=<senha>,rw,uid=$(id -u),gid=$(id -g)
      ```
   2. Ajuste `.env`:
      ```
      QVF_DIR=/mnt/serra14
      QVF_HOST_PATH=/mnt/serra14
      ```

Em ambos os casos, o scanner tratará o diretório mapeado como fonte oficial dos `.qvf`.

## Executando localmente

### Scanner (varredura única)
```bash
python -m app.main
```

### Scanner em modo contínuo
```bash
python -m app.scripts.watch_qvf
```
- Usa `WATCH_MODE` para decidir entre polling (`time.sleep`) e watchdog (eventos em tempo real). Se `WATCH_MODE=watchdog` e o pacote `watchdog` estiver instalado, o scanner reage imediatamente às alterações.

### Webhook (FastAPI)
```bash
uvicorn webhook_gemini_whatsapp:app --host 0.0.0.0 --port 8001
```
- O endpoint `POST /enviar` valida o token Bearer, monta o prompt, consulta o Gemini (via `httpx`) e tenta enviar o template WhatsApp (com retry/backoff via Tenacity). Caso falhe, usa fallback texto.
- Logs seguem o formato definido em `LOG_FORMAT` (`json` por padrão) com masking automático de segredos.

### Scripts auxiliares
- `python -m app.scripts.init_db` – inicializa o schema (ou use Alembic, ver abaixo).
- `python -m app.scripts.manage_permissions --panel-file Vendas.qvf --phone +5581999990012 --permission admin`
- `python -m app.scripts.make_test_qvf --name Demo.qvf --update`

## Docker
O `docker-compose.yml` monta automaticamente o caminho configurado em `QVF_HOST_PATH` dentro dos containers (tanto para scanner quanto para webhook) e compartilha um volume SQLite (`sqlite_data`).

```bash
export QVF_HOST_PATH=Z:\         # Windows (drive mapeado)
# ou
export QVF_HOST_PATH=/mnt/serra14 # Linux (share montada)

docker-compose up --build
```

> Ajuste o `.env` para usar `QVF_DIR=/app/qvf` quando estiver rodando via Docker.

## Migrações (Alembic)
- Arquivos em `alembic/` com `env.py` apontando para `DATABASE_URL` do `.env`.
- Migração inicial: `alembic/versions/0001_initial.py`.

Comandos úteis:
```bash
alembic upgrade head
alembic revision -m "descricao"  # gera nova migração
```

## Testes
A suíte usa `pytest` com fixtures que configuram um SQLite temporário em disco.
```bash
pytest
```
Cobertura básica:
- `compute_diff` (added/removed/changed)
- `extract_qvf_snapshot` (ZIP e fallback não-ZIP)
- `check_one_qvf` (primeira execução, sem alterações, com alterações)
- `Repo.get_authorized_phones`

## Observabilidade
- `LOG_FORMAT=json` habilita logs estruturados com campos adicionais (`panel_id`, `file_name`, `hash_prefix`).
- Segredos (`SCANNER_TOKEN`, tokens WhatsApp/Gemini) são mascarados antes de imprimir no log.
- Níveis customizados mantidos (`OK` para entregas bem-sucedidas).

## Fluxo resumido
1. Scanner varre `QVF_DIR`, calcula SHA256; ignora primeira execução para notificação, mas persiste snapshots.
2. Diferença real → payload com diffs + telefones autorizados filtrados (`PermissionLevel`).
3. Notificação enviada ao webhook com Bearer token.
4. Webhook gera resumo (Gemini) e tenta template WhatsApp (fallback texto); resposta JSON inclui entregas, falhas e mensagem de preview.

---
Dúvidas comuns:
- **Share inacessível:** verifique credenciais/montagem antes de iniciar o scanner.
- **Webhook 401:** confirme que `SCANNER_TOKEN` coincide no scanner e no webhook.
- **Sem destinatários:** use `app.scripts.manage_permissions` para garantir permissões mínimas de acordo com `DEFAULT_MIN_PERMISSION`.
