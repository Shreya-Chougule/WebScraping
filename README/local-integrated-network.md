# Local ScrapeScout run modes

Run commands from the integration workspace root in PowerShell. The synthetic demo and Supabase-backed application use separate backend entry points. The demo launcher remains loopback-only.

## Local synthetic demo

Start the backend in one terminal:

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'
& 'C:\Python313\python.exe' -m backend.run_demo
```

Start the frontend in a second terminal:

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration\frontend'
$env:HOST = '127.0.0.1'
$env:REACT_APP_API_BASE_URL = 'http://127.0.0.1:8010'
$env:REACT_APP_DEMO_MODE = 'true'
npm start
```

The demo uses synthetic, process-local identities and records only.

## Local integrated application

Start the authenticated Supabase-backed API in one terminal:

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'
$env:SCRAPESCOUT_BIND_HOST = '127.0.0.1'
$env:SCRAPESCOUT_BIND_PORT = '8000'
& 'C:\Python313\python.exe' -m backend.run_integrated
```

Start the frontend in a second terminal:

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration\frontend'
$env:HOST = '127.0.0.1'
$env:REACT_APP_API_BASE_URL = 'http://127.0.0.1:8000'
$env:REACT_APP_DEMO_MODE = 'false'
npm start
```

The integrated UI uses the authenticated API and durable repositories. Missing features return their actual backend errors; they do not switch to demo records.

## LAN integrated application (requires owner approval before binding or opening firewall)

Use a TLS certificate already issued for the chosen private interface address and trusted by each test device. Its subject alternative names must include the selected address. Do not use a public listener or wildcard CORS.

In a PowerShell terminal, discover the preferred private IPv4 address:

```powershell
$route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric, InterfaceMetric | Select-Object -First 1
$lanIp = Get-NetIPAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 |
  Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -notmatch '^(127\.|169\.254\.)' } |
  Select-Object -First 1 -ExpandProperty IPAddress
if (-not $lanIp) { throw 'No preferred private IPv4 address was found.' }
$lanIp
```

After the owner approves exposing these two services to the private LAN, start the API in one terminal. Replace the certificate and key paths with existing files whose certificate is valid for `$lanIp`:

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'
$env:SCRAPESCOUT_ALLOW_LAN = 'true'
$env:SCRAPESCOUT_BIND_HOST = $lanIp
$env:SCRAPESCOUT_BIND_PORT = '8000'
$env:SCRAPESCOUT_TLS_CERT_FILE = 'C:\path\to\lan-certificate.pem'
$env:SCRAPESCOUT_TLS_KEY_FILE = 'C:\path\to\lan-private-key.pem'
$env:FRONTEND_ORIGINS = "https://${lanIp}:3000"
& 'C:\Python313\python.exe' -m backend.run_integrated
```

Start the frontend in another terminal using the same LAN address and trusted certificate:

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration\frontend'
$env:HOST = $lanIp
$env:PORT = '3000'
$env:HTTPS = 'true'
$env:SSL_CRT_FILE = 'C:\path\to\lan-certificate.pem'
$env:SSL_KEY_FILE = 'C:\path\to\lan-private-key.pem'
$env:REACT_APP_API_BASE_URL = "https://${lanIp}:8000"
$env:REACT_APP_DEMO_MODE = 'false'
npm start
```

Open `https://<the-discovered-private-IP>:3000` on the local machine and a second device on the same trusted private network. A Windows Firewall inbound rule scoped to the Private profile and the local subnet may be needed for TCP ports 3000 and 8000. No firewall change is made by these commands; obtain owner approval before creating one. Do not use these commands on a public network.

## Assistant data-sharing control

Gemini credentials and model selection are configured only in the backend environment. `LLM_ALLOW_EXTERNAL_DATA` defaults to `false`. When explicitly enabled after organizational approval, the authenticated user must confirm each prompt and server-side DLP may still block it. Gemini receives only the current prompt: conversation history, Knowledge Base excerpts and internal application data stay local. Authorized internal project, deal, assignment, follow-up, analytics and Knowledge Base questions use tenant-scoped backend retrieval and remain local. The UI checks `/chat/status`, presents per-message consent when generation is available, and reports provider errors without deterministic fallback.
