import requests

# Onde você guardou os certificados
CERTS = r"C:\qlik-certificados"

# O servidor do Qlik de desenvolvimento
url = "https://qlik.example.local:4242/qrs/about?xrfkey=ABCDEFG123456789"

headers = {
    "x-qlik-xrfkey": "ABCDEFG123456789",
    "hdr-usr": "TRF5\\REMOVIDO_QLIK_USER_ID",
}

response = requests.get(
    url,
    headers=headers,
    verify=f"{CERTS}\\root.pem",
    cert=(f"{CERTS}\\client.pem", f"{CERTS}\\client_key.pem")
)

print("STATUS:", response.status_code)
print("RESPOSTA:", response.text)
