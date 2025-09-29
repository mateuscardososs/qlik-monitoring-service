# Monitor QVF WhatsApp

Pipeline em Python 3.11+ que monitora arquivos `.qvf`, detecta mudanças por hash, extrai snapshots estruturados e envia payloads para um webhook responsável por acionar o Gemini e entregar mensagens no WhatsApp.

## Requisitos
- Python 3.11 ou superior
- Dependências listadas em `requirements.txt`

## Instalação
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Configuração de ambiente
Crie um arquivo `.env` na raiz com as variáveis abaixo (ajuste conforme necessário):
```
DATABASE_URL=sqlite:///./app.db
QVF_DIR=./app/dados
GEMINI_WEBHOOK_URL=http://127.0.0.1:8001/enviar
GEMINI_API_KEY=SEU_TOKEN_GEMINI
DEFAULT_MIN_PERMISSION=nivel1
HTTP_TIMEOUT=45
```

Para o webhook (`webhook_gemini_whatsapp.py`), reutilize o mesmo `.env` ou crie outro contendo:
```
GEMINI_API_KEY=SEU_TOKEN_GEMINI
GEMINI_MODEL=gemini-1.5-flash
HTTP_TIMEOUT=45

# Envio real via WhatsApp (opcional)
WHATSAPP_TOKEN=EAAG...
WHATSAPP_PHONE_NUMBER_ID=123456789012345
WHATSAPP_API_BASE=https://graph.facebook.com/v19.0
```

Hierarquia de permissão: `nivel3 < nivel2 < nivel1 < admin`. O filtro mínimo é definido por `DEFAULT_MIN_PERMISSION`.

## Banco de dados e permissões
```bash
python -m app.scripts.init_db
python -m app.scripts.manage_permissions --panel-file Vendas_Nacional.qvf --phone +5581999999999 --permission admin
```

Use `app.scripts.manage_permissions` para atualizar permissões por painel/telefone. O script `app.scripts.seed` populará exemplos usando os QVF existentes.

## Gerar QVF de teste
```bash
python -m app.scripts.make_test_qvf --name Vendas_Nacional.qvf
python -m app.scripts.make_test_qvf --name Vendas_Nacional.qvf --update
```
O script gera um pacote `.qvf` sintético com metadados (`LoadScript.txt`, `LoadModel.json`, `DocumentMetadata.xml`) para facilitar os diffs.

## Executar o monitor
```bash
python -m app.main
```
O serviço:
- varre `QVF_DIR` por arquivos `.qvf`;
- calcula SHA256 e compara com o histórico (idempotência garantida por hash);
- armazena snapshot/diff em SQLite;
- monta payload e envia ao webhook se houver destinatários com permissão ≥ `DEFAULT_MIN_PERMISSION`.

Logs incluem `panel_id` e `file_name` em todas as mensagens relevantes. Erros de ZIP/I/O são tratados em modo degradado (warning) e não interrompem o restante dos painéis.

### Execução contínua (opcional)
```bash
python -m app.scripts.watch_qvf
```
Observa o diretório de QVF e reexecuta o pipeline quando detectar alterações.

## Webhook Gemini + WhatsApp
Execute em processo separado:
```bash
python webhook_gemini_whatsapp.py
```
O endpoint `POST /enviar`:
- recebe o payload do monitor;
- gera prompt estruturado (`build_prompt`) com foco em “de → para” e manifest;
- chama o Gemini (REST oficial) e produz mensagem executiva (fallback automático se o Gemini falhar ou estiver sem chave);
- envia via WhatsApp Cloud API quando credenciais estiverem configuradas (`WHATSAPP_TOKEN`/`WHATSAPP_PHONE_NUMBER_ID`).

## QA manual sugerido
1. Criar `.qvf` novo (`make_test_qvf`). Rodar `python -m app.main`: painel, hash e snapshot são salvos; nenhuma notificação é enviada na primeira execução.
2. Rodar `python -m app.main` novamente sem alterações: log `Nenhuma alteracao detectada`, nenhum POST.
3. Atualizar o arquivo (`make_test_qvf --update`) e rodar `python -m app.main`: diff registrado, payload enviado ao webhook, apenas números com permissão ≥ `DEFAULT_MIN_PERMISSION` recebem.
4. Alterar `DEFAULT_MIN_PERMISSION=admin`, repetir passo anterior e observar que somente admins recebem.
5. Corromper o `.qvf` (ex.: truncar o arquivo) e rodar o monitor: log WARNING sobre QVF inválido, sem crash.
6. Simular erro de rede no webhook (derrubar serviço): monitor registra `Falha ao chamar webhook` e continua com os demais painéis.

## Agendamento
- **Windows Task Scheduler:** crie tarefa chamando `python.exe -m app.main` com o ambiente preparado.
- **cron (Linux/macOS):** adicione entrada no crontab apontando para o script dentro do virtualenv, ex.: `*/15 * * * * /caminho/app/.venv/bin/python -m app.main`.

## Troubleshooting
- Sem destinatários: verifique permissões com `app.scripts.manage_permissions` e o valor de `DEFAULT_MIN_PERMISSION`.
- Webhook não recebe: confirme `GEMINI_WEBHOOK_URL`, disponibilidade do serviço e token (não logado nos arquivos).
- QVF inválido: logs informarão `Snapshot invalido ...`; gere novo `.qvf` via script.
- Timeout de rede: ajuste `HTTP_TIMEOUT` no `.env`.
- Banco SQLite: o caminho em `DATABASE_URL` é criado automaticamente (diretórios pais). Use `sqlitebrowser` para inspeção se necessário.
