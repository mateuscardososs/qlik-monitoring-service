import os
import sys
import logging

# Configuração de logging básica para o teste (nível DEBUG para ver o tráfego JSON)
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(name)s - %(message)s')

# --- Correção de Imports ---
# Garante que o diretório 'appwpp' (o nível acima de 'src' e 'tests') esteja no PATH
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Importações corrigidas:
# 1. QlikEngineClient (do src/qlik/engine_client)
from src.qlik.engine_client import QlikEngineClient

# 2. settings (do src/configs/settings)
from src.configs.settings import get_settings 

# Carrega a instância de settings (aqui ele lê o seu .env)
settings = get_settings()

client = None

try:
    # 1. Instanciar o Cliente (aqui ocorre a validação dos caminhos .pem e a conexão global)
    # 'wire_logging=True' é essencial para debug da rede
    print("Iniciando o cliente e validando certificados...")
    client = QlikEngineClient(settings, wire_logging=True)

    # 2. Teste Global: Listar Apps (GetDocList)
    print("Conexão Global estabelecida. Buscando lista de Apps...")
    app_list = client.get_app_list()
    
    print("\n✅ Sucesso: Lista de Apps Acessíveis:")
    print(f"Total de Apps: {len(app_list)}")
    # Exibe os 5 primeiros apps
    print(app_list[['qDocId', 'qTitle']].head()) 
    
    # 3. Teste de Documento: Abrir um App e Extrair KPI
    if not app_list.empty:
        # Pega o ID do primeiro App encontrado para o teste
        primeiro_app_id = app_list['qDocId'].iloc[0] 
        print(f"\nAbrindo App para teste (ID: {primeiro_app_id})...")
        
        client.open_doc(primeiro_app_id)
        print(f"✅ Sucesso: App {primeiro_app_id} aberto. Handle do documento: {client._doc_handle}")
        
        # --- TESTE DE EXTRAÇÃO: AVALIANDO KPI ---
        
        print("\n--- TESTE DE EXTRAÇÃO: AVALIANDO KPI ---")
        
        # Expressão Qlik para contar o número de tabelas distintas no App (deve funcionar universalmente)
        # Se falhar, verifique se a sintaxe Qlik é suportada pelo seu App
        kpi_expression = "=Count(distinct $Table)"
        
        # O método evaluate_ex está agora definido no QlikEngineClient
        kpi_value = client.evaluate_ex(kpi_expression)
        
        print(f"Expressão Qlik: {kpi_expression}")
        print(f"Resultado do KPI: {kpi_value}")

        # --- TESTE DE EXTRAÇÃO: GET LAYOUT ---
        print("\n--- TESTE DE EXTRAÇÃO: OBTENDO LAYOUT ---")
        layout = client.get_layout()
        # O layout contém metadados como título e última recarga
        print(f"Propriedades do Layout do App: qTitle='{layout.get('qTitle')}', qLastReloadTime='{layout.get('qLastReloadTime')}'")
        
    else:
        print("\nNenhum aplicativo encontrado ou lista vazia.")
        
except Exception as e:
    print(f"\n❌ ERRO CRÍTICO ENCONTRADO:")
    print(e)

finally:
    if client:
        client.close()
        print("\nConexão WebSocket fechada.")