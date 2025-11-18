import requests
import warnings
from requests.packages.urllib3.exceptions import InsecureRequestWarning

CERTS = r"certificados"

url = "https://qlik.example.local:4242/qrs/about?xrfkey=ABCDEFG123456789"

headers = {
    "x-qlik-xrfkey": "ABCDEFG123456789",
    "X-Qlik-User": "UserDirectory=TRF5;UserId=REMOVIDO_QLIK_USER_ID",
}

warnings.filterwarnings('ignore', category=InsecureRequestWarning)

try:
    response = requests.get(
        url,
        headers=headers,
        verify=False,
        cert=(f"{CERTS}\\client.pem", f"{CERTS}\\client_key.pem")
    )

    print("STATUS:", response.status_code)
    if response.status_code == 200:
        print("RESPOSTA (Sucesso):", response.json())
    else:
        print("RESPOSTA (Erro):", response.text)

except requests.exceptions.RequestException as e:
    print(f"Erro ao fazer a requisição: {e}")