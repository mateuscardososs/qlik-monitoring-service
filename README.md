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
- Em producao, use `ENV=prod`, HTTPS e `ADMIN_COOKIE_SECURE=true`.
- Defina `APP_TIMEZONE` para exibicao local; expressoes `schedule_cron` continuam em UTC.

Antes de qualquer liberacao interna, substitua todos os valores `change-me`,
`sua-senha` ou equivalentes. Use uma senha administrativa exclusiva e gere
`ADMIN_SECRET_KEY` com pelo menos 32 bytes aleatorios, por exemplo:
```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```
Nao reutilize esse segredo como senha, token do scanner ou credencial de provedor.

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
1. Entre em `/admin`, faca login e ative o **Modo configuracao** no Dashboard.
2. Cadastre ou edite um painel em **Paineis** com nome, identificador interno e ID do app Qlik.
3. Use **Testar Qlik** e **Validar filtros** antes de liberar notificacoes.
4. Em **Objetos**, escolha o painel, use **Buscar no Qlik** e importe os indicadores desejados.
5. Cadastre contatos em **Contatos** e abra **Paineis e horarios** para definir seus recebimentos.
6. Em **Recebimento**, revise nivel, resumo, canal e status de cada vinculo.
7. Em **Regras**, configure frequencia, intervalo, objeto e canal. Uma regra por painel e suportada nesta versao.
8. Faca um envio manual para apenas um contato de teste.
9. Revise **Historico**, desative o modo configuracao e acompanhe o primeiro envio automatico.

Filtros dinamicos aceitos:
- `**CURRENT_YEAR**`, `**CURRENT_MONTH_SHORT**` e `**CURRENT_MONTH_NAME**` para o periodo atual.
- `**PREVIOUS_YEAR**`, `**PREVIOUS_MONTH_SHORT**` e `**PREVIOUS_MONTH_NAME**` para o fechamento anterior.
- A tela de paineis permite listar campos, buscar valores reais e validar o JSON sem salvar alteracoes.
- Em **Editar painel**, use o construtor visual para adicionar campo/valor, clique em **Validar filtros** e depois em **Pre-visualizar relatorio**. A previa consulta o Qlik, mas nao envia notificacao.

Regras e canais:
- Regra inativa, painel inativo ou objeto inativo nao executa.
- Se a regra define canal, esse canal prevalece.
- Se a regra nao define canal, vale o canal preferido do contato.
- Cron por regra ainda nao esta habilitado; use frequencia/intervalo na regra ou `schedule_cron` no painel.
- O `schedule_cron` e executado em UTC. O admin mostra uma conversao aproximada para `APP_TIMEZONE` na data atual.
- Um envio manual equivalente dentro de `NOTIFICATION_DEDUP_WINDOW_MINUTES` exige uma segunda confirmacao para ser forcado; o reenvio fica auditado no Historico.

Diagnostico:
- `docker compose ps` mostra se `web`, `watcher` e `scheduler` estao em execucao.
- `docker compose logs -f web watcher scheduler` mostra falhas de webhook, Qlik e envio.
- A tela **Status** mostra ultimas execucoes registradas em `system_runs`.
- A tela **Historico** mostra quem recebeu, por qual canal, origem, filtros resolvidos e resposta resumida do provedor.
- Em erro de Qlik, use **Listar campos**, busque o valor real e execute **Validar filtros**.
- Em erro de e-mail/WhatsApp/Gemini, confira **Status**, depois `podman compose logs --tail 200 web`.

Para uma manutencao curta, prefira o **Modo configuracao**: scheduler e watcher
continuam saudaveis, mas nao enviam. Para interromper os processos por completo:
```bash
podman compose stop scheduler watcher
podman compose start scheduler watcher
```
Depois de reiniciar, confirme o modo configuracao e os logs antes de liberar envios.

Seguranca:
- `ADMIN_SECRET_KEY` e obrigatorio e separado de `SCANNER_TOKEN`.
- Em `ENV=prod`, o startup recusa usuario ausente, senha administrativa com menos de 14 caracteres ou pouca variedade, chave de sessao com menos de 32 caracteres variados, token do scanner fraco e cookie inseguro.
- O cookie admin usa `HttpOnly` e `SameSite=Lax`; em producao tambem e obrigatoriamente `Secure`.
- A protecao CSRF e basica para uso interno. Publique a area admin somente em rede confiavel ou atras de VPN/proxy autenticado.

### Credenciais que devem ser rotacionadas

Considere comprometido todo valor que ja esteve em commit, log, mensagem ou imagem. Rotacione, sem registrar os novos valores no Git:

- senha do PostgreSQL e URLs de banco que a contenham;
- `SCANNER_TOKEN`, `ADMIN_PASSWORD` e `ADMIN_SECRET_KEY`;
- `GEMINI_API_KEY`;
- `SMTP_PASSWORD` e qualquer senha de aplicativo SMTP;
- `META_PERMANENT_TOKEN` e credenciais associadas ao numero do WhatsApp;
- certificados cliente/servidor Qlik, respectivas chaves privadas e, se aplicavel, `QLIK_XRFKEY`;
- tokens ou credenciais eventualmente gravados em arquivos `*.log`, dumps, payloads e backups.

Depois da rotacao, invalide/revogue os valores antigos nos respectivos provedores. Nao basta remove-los do Git.

### Limpeza segura do historico Git

Nao execute esta operacao no diretorio de trabalho com alteracoes locais. Combine uma janela com todos os colaboradores e use um clone espelho descartavel:

```bash
python -m pip install git-filter-repo
git filter-repo --version
git clone --mirror <URL-DO-REPOSITORIO> appwpp-sanitizado.git
cd appwpp-sanitizado.git
git filter-repo --path .env --path certificados/ --path-glob '*.qvf' --path-glob '*.pem' --path-glob '*.key' --path-glob '*.pfx' --path-glob '*.p12' --invert-paths
git rev-list --objects --all | grep -E '(^|/)(\.env|certificados/)|\.(qvf|pem|key|pfx|p12)$'
git fsck --full
```

O comando de verificacao nao deve listar arquivos sensiveis. Revise o clone, mantenha um backup restrito durante a janela e somente entao, com autorizacao e protecoes de branch coordenadas, publique o historico reescrito:

```bash
git push --force --mirror
```

Todos os clones e branches antigos precisam ser descartados ou reclonados. Reescrever o historico altera hashes de commits e pode interromper PRs, tags e automacoes. Mesmo depois da limpeza, rotacione todas as credenciais antigas.

### Boas praticas de operacao

- Ative o **Modo configuracao** antes de cadastrar muitos contatos, recebimentos ou regras.
- Novos paineis e regras iniciam pausados; valide tudo antes de reativar.
- Faca o primeiro envio apenas para o seu contato e confirme painel, filtros, canal e destinatario no modal.
- Valide campos e valores do Qlik antes de ativar uma regra gerencial.
- Confira o Historico depois do primeiro disparo e investigue estados `Erro` ou `Deduplicado`.
- Use tokens `CURRENT` para acompanhamento corrente e `PREVIOUS` para fechamento do mes anterior.
- Mantenha o admin atras de VPN ou proxy interno e use HTTPS com `ADMIN_COOKIE_SECURE=true`.

### Checklist antes de liberar para gerencia

1. Mantenha o **Modo configuracao** ativo durante todo o cadastro e homologacao.
2. Confirme que `.env`, `certificados/`, `qvf/` e ambientes virtuais nao aparecem em `git ls-files` nem no contexto da imagem.
3. Rotacione PostgreSQL, scanner, admin, Gemini, SMTP, WhatsApp e certificados/chaves Qlik que tenham sido expostos.
4. Limpe o historico Git em clone espelho, revise o resultado e coordene a reescrita com todos os colaboradores.
5. Configure `ENV=prod`, HTTPS, proxy/VPN, `ADMIN_COOKIE_SECURE=true`, senha admin forte e chaves distintas.
6. Valide campos, valores, tokens resolvidos e a previa do relatorio no Qlik real.
7. Deixe apenas o contato de teste ativo e faca um unico envio manual confirmado.
8. Confira no **Historico** destinatario, origem, filtros, status e resposta sanitizada do provedor.
9. Revise UTC/`APP_TIMEZONE`, cron e regra: quando `schedule_cron` existe no painel, ele tem prioridade sobre a regra periodica.
10. Ative a regra e os destinatarios gerenciais somente depois da validacao, desativando o modo configuracao em janela acompanhada.
11. Monitore `web`, `scheduler` e `watcher` no primeiro ciclo; diante de comportamento inesperado, reative imediatamente o modo configuracao.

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
2. Suba tudo com `docker compose up -d --build` ou `podman compose up -d --build`.
3. Confirme com `podman compose ps -a`; o migrator deve terminar com código `0`.
4. O Postgres usa o volume persistente `postgres_data`; QVFs e certificados são montados somente para leitura.
5. Consulte logs com `podman compose logs --tail 200 migrator web scheduler watcher`.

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
- Se não houver `schedule_cron`, o scheduler processa regras periódicas (`daily`, `weekly`, `monthly` e `interval`). O watcher processa apenas regras `on_change_only`, evitando que os dois serviços enviem a mesma regra.

### Segurança operacional de notificações

- Novos painéis e regras são criados com notificações pausadas. Ative somente após concluir objetos, contatos e recebimentos.
- O Dashboard oferece o **Modo configuração**, que pausa scheduler e watcher para todo o sistema. Também é possível pausar por painel ou regra.
- `NOTIFICATION_DEDUP_WINDOW_MINUTES` define a janela anti-spam (padrão: `60`). Envios automáticos equivalentes no mesmo período são bloqueados antes de chamar e-mail/WhatsApp.
- Envios manuais exigem confirmação e permitem escolher um único destinatário ou todos os contatos autorizados.

## Testes
- Unitários: `PYTHONPATH=./src pytest tests/unit`
- Scripts manuais (integração real com Qlik): `tests/manual/` (executar manualmente; não fazem parte da suíte automatizada).

## Migrações
- Alembic configurado em `alembic/`.  
  `alembic upgrade head` para aplicar, `alembic revision -m "msg"` para criar novas migrações.
