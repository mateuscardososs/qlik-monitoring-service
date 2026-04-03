# Monitor QVF via WhatsApp & Email

Pipeline em Python 3.11+ que monitora arquivos `.qvf`, calcula diffs estruturados, resume mudanças com Gemini e envia notificações por WhatsApp Cloud API e e-mail. Inclui scanner, webhook FastAPI, agendador e scripts utilitários.

## Estrutura do Projeto
```
appwpp/
  README.md
  .env.example
  docker-compose.yml
  Dockerfile.webhook
  Dockerfile.scanner
  requirements.txt

  scripts/
    send_kpi_report.py        # extrai KPIs de um app Qlik e envia email HTML
    init_db.py                # inicializa o banco apontado em DATABASE_URL
    manage_permissions.py     # concede/atualiza permissões para telefones
    debug/
      dump_layouts_basic.py   # debug manual de layouts via websocket cru

  src/
    configs/                  # carregamento e validação de variáveis de ambiente
    api/                      # FastAPI webhook (Gemini + WhatsApp + email)
    qlik/                     # scanner, watcher, scheduler e cliente QIX
    mail_utils/               # utilitário de email SMTP
    legacy/                   # código legado isolado (não usado no fluxo principal)
    utils/                    # ORM e repositório

  tests/
    conftest.py               # fixtures globais
    unit/                     # suíte automatizada pytest
    manual/                   # scripts de integração Qlik (execução manual)

  certificados/               # certificados cliente/servidor (não versionar em produção)
  alembic/                    # migrações
```

## Pré-requisitos
- Python 3.11 ou 3.12
- `pip` e `virtualenv`
- Acesso aos certificados Qlik e às credenciais das integrações (Gemini, WhatsApp, SMTP)

## Configuração do Ambiente
1. Copie `.env.example` para `.env` e preencha os valores.
2. Crie e ative o ambiente virtual:
   ```bash
   python -m venv .venv
   .venv/Scripts/activate      # Windows
   source .venv/bin/activate   # Linux/macOS
   ```
3. Instale dependências:
   ```bash
   pip install -r requirements.txt
   ```
4. Copie `.env.example` para `.env` e preencha (não versione `.env` nem certificados).

## Execução Local (PYTHONPATH=./src)
- Scanner (varredura única):  
  `PYTHONPATH=./src python -m qlik.scanner`
- Watcher contínuo (polling/watchdog):  
  `PYTHONPATH=./src python -m qlik.watch`
- Webhook FastAPI:  
  `PYTHONPATH=./src uvicorn api.webhook:app --host 0.0.0.0 --port 8001`

## Execução com Docker
1. Garanta `.env` preenchido; para containers use `QVF_DIR=/app/qvf`.
2. Suba tudo:  
   `docker-compose up --build`
3. O volume `QVF_HOST_PATH` é montado em `/app/qvf` e o SQLite fica em `sqlite_data`.

## Scripts Úteis
- `python scripts/init_db.py` — cria o banco conforme `DATABASE_URL`.
- `python scripts/manage_permissions.py --panel-file Vendas.qvf --phone +5581999990012 --permission admin`
- `python scripts/send_kpi_report.py` — extrai KPIs do app configurado e envia email HTML.
- `python scripts/manage_panel_objects.py --panel-id 1 --object "id=abc,type=kpi,name=Vendas,position=1"` — cadastra/atualiza objetos (panel_objects) para snapshots semânticos.
- `PYTHONPATH=./src python -m qlik.tools.make_test_qvf --name Demo.qvf --update` — gera/atualiza QVF demo.
- `PYTHONPATH=./src python -m mail_utils.send_email_only --to seu@email` — teste rápido de SMTP.

### Configurando objetos para snapshots semânticos
- Use `scripts/manage_panel_objects.py` para registrar os objetos de um painel no banco (tabela panel_objects).
- Exemplo criando/atualizando via arquivo:  
  `python scripts/manage_panel_objects.py --panel-file Vendas.qvf --object "id=adJGEL,type=kpi,name=Receita,position=1" --object "id=chart123,type=hypercube,name=Detalhe"`  
- Se o painel já existir, prefira `--panel-id 42` em vez de `--panel-file`.

## Fluxo Scanner + Webhook
1. **scanner/watch** calcula SHA256, snapshot e diff do QVF; busca contatos autorizados e envia payload para o webhook.
2. **webhook** valida token, gera resumo no Gemini, tenta WhatsApp (template e fallback texto) e e-mail (SMTP).
3. **scheduler** dispara notificações periódicas, priorizando `schedule_cron` dos painéis e, na ausência dele, regras `panel_notification_rules` (daily/weekly/monthly ou interval_seconds).

## Agendamento
- Preencha `schedule_cron` no painel (ex.: `0 8 * * *` para 8h UTC diariamente). O scheduler usa `croniter` e grava `last_scheduled_notification_at` após cada envio.
- Se não houver `schedule_cron`, continuam valendo as regras de `panel_notification_rules` (frequency/interval_seconds), usadas também pelo watcher para notificações por alteração.

## Testes
- Unitários: `PYTHONPATH=./src pytest tests/unit`
- Scripts manuais (integração real com Qlik): `tests/manual/` (executar manualmente; não fazem parte da suíte automatizada).

## Migrações
- Alembic configurado em `alembic/`.  
  `alembic upgrade head` para aplicar, `alembic revision -m "msg"` para criar novas migrações.
