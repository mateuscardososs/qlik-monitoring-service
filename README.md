# Monitor QVF via WhatsApp & Email

## Operacao admin atualizada

URL do admin: `http://localhost:8000/admin`.

Configuracao minima no `.env`:
- `POSTGRES_DB`, `POSTGRES_USER` e `POSTGRES_PASSWORD` para o Postgres gerenciado pelo Compose.
- `COMPOSE_DATABASE_URL=postgresql+pg8000://...@db:5432/...` para os containers.
- `DATABASE_URL=postgresql+pg8000://...@localhost:5433/...` para testes locais fora do Compose.
- `ADMIN_USERNAME`, `ADMIN_PASSWORD` e `ADMIN_SECRET_KEY`.
- `SCANNER_TOKEN` para proteger o webhook `/enviar`.
- `QVF_HOST_PATH` e `CERT_HOST_PATH` para montar QVFs/certificados no container.
- Variaveis Qlik, WhatsApp e SMTP conforme o ambiente real.
- Em HTTPS/producao, use `ENV=prod` ou `ADMIN_COOKIE_SECURE=true`.

Subida completa:
```bash
docker compose up -d --build
```

Servicos do Compose:
- `db`: Postgres interno, persistido em volume `postgres_data` e exposto no host em `localhost:5433`.
- `migrator`: executa `alembic upgrade head` antes dos demais servicos.
- `web`: FastAPI, webhook `/enviar` e interface administrativa.
- `watcher`: monitora Qlik Engine e envia payloads ao webhook.
- `scheduler`: processa regras de notificacao e `schedule_cron` dos paineis.

Banco externo:
- Para usar um Postgres externo em vez do `db` do Compose, defina `COMPOSE_DATABASE_URL` apontando para esse banco.
- Dentro de containers, nao use `localhost` para banco externo no host; use um host acessivel pela rede do container.

Para rodar migrations manualmente:
```bash
docker compose run --rm migrator
```

Fluxo pela tela:
1. Entre em `/admin` e faca login.
2. Cadastre um painel em **Paineis** com nome, `file_name` e `qlik_app_id`.
3. Use **Testar Qlik** para validar a conexao com o app.
4. Em **Objetos**, escolha o painel e use **Buscar no Qlik** para importar objetos.
5. Cadastre contatos em **Contatos** com telefone, e-mail e canal preferido.
6. Em **Recebimento**, vincule contatos ao painel.
7. Em **Regras**, configure frequencia, intervalo, objeto e canal.
8. Acompanhe entregas em **Historico** e processos em **Status**.

Regras e canais:
- Regra inativa, painel inativo ou objeto inativo nao executa.
- Se a regra define canal, esse canal prevalece.
- Se a regra nao define canal, vale o canal preferido do contato.
- Cron por regra ainda nao esta habilitado; use frequencia/intervalo na regra ou `schedule_cron` no painel.

Diagnostico:
- `docker compose ps` mostra se `web`, `watcher` e `scheduler` estao em execucao.
- `docker compose logs -f web watcher scheduler` mostra falhas de webhook, Qlik e envio.
- A tela **Status** mostra ultimas execucoes registradas em `system_runs`.
- A tela **Historico** mostra quem recebeu, por qual canal, quando e se houve erro.

Seguranca:
- `ADMIN_SECRET_KEY` e obrigatorio e separado de `SCANNER_TOKEN`.
- O cookie admin usa `SameSite=Lax`; em producao/HTTPS tambem deve usar `secure`.
- A protecao CSRF e basica para uso interno. Publique a area admin somente em rede confiavel ou atras de VPN/proxy autenticado.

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
