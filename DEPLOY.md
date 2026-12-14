# Deploy on AWS EC2 (Docker + Caddy, automatic HTTPS)

The app runs in Docker behind Caddy, which gets a free HTTPS certificate automatically (the browser mic only works on https). No domain is needed: `<ip>.sslip.io` points to your server's IP.

## 1. Launch the instance (AWS console)
EC2 → **Launch instance**:
- **Name:** `voice-agent`
- **AMI:** Ubuntu Server 24.04 LTS
- **Instance type:** `t3.micro` (free-tier eligible) or `t3.small`
- **Key pair:** create one and download the `.pem` (only needed for SSH from your PC)
- **Network settings:** tick **Allow SSH**, **Allow HTTPS** and **Allow HTTP** from the internet (HTTP is needed for the certificate)
- **Storage:** 15 GiB gp3
- **Launch**, then copy the instance's **Public IPv4 address**, e.g. `13.233.10.20`

Your domain is the IP with dashes + `.sslip.io`, e.g. `13-233-10-20.sslip.io`.

## 2. Connect
Select the instance → **Connect** → **EC2 Instance Connect** → **Connect** (opens a terminal in the browser).

## 3. Install Docker
```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker ubuntu
newgrp docker
```

## 4. Get the code and set the keys
```bash
git clone https://github.com/boopal2003/cascaded-voice-agent.git
cd cascaded-voice-agent
cp .env.example .env
nano .env
```
In `.env`, fill in your API keys and add your domain on a new line:
```
DOMAIN=13-233-10-20.sslip.io
```
Save with `Ctrl+O`, `Enter`, exit with `Ctrl+X`.

## 5. Start
```bash
docker compose up -d --build
docker compose logs -f
```
Wait for Caddy to log that the certificate was obtained (about 30 seconds), then press `Ctrl+C` (the app keeps running).

Open **`https://13-233-10-20.sslip.io`** (your own domain).

## Day-to-day
| Task | Command |
|---|---|
| See logs | `docker compose logs -f voice` |
| Pause the app | `docker compose stop` |
| Start again | `docker compose start` |
| Update to the latest code | `git pull && docker compose up -d --build` |
| Remove the containers | `docker compose down` |

## Stop or delete the server
- **Stop the instance** (EC2 → Instance state → Stop): no compute cost while stopped. The public IP changes on the next start, so update `DOMAIN` in `.env` and run `docker compose up -d`.
- **Terminate the instance**: deletes the server and its disk; nothing more is billed.

## Notes
- Live sessions spend your API credits. Anyone with the link can use it, so share it only with people you choose and stop the instance when you are done.
- The comparison page's Gemini Live columns run only if `COMPARE_LIVE_FULL` / `COMPARE_LIVE_GATED` are `true` in `.env` (about 3× the cost of a normal session).
