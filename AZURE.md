# Hosting on Azure App Service (Linux container)

Data (database, audit logs, uploads) lives in `/home/data` on the persistent App Service storage.
That storage is a network share (Azure Files), so SQLite runs **without WAL** and on **one instance** here.

## One-time setup (Azure CLI / Cloud Shell, Bash)

Run this from the folder of this repository. Pick unique names for `ACR` and `APP`.

```bash
RG=kvkprep-rg
LOC=westeurope
ACR=kvkprepacr$RANDOM          # lower-case letters and digits only
PLAN=kvkprep-plan
APP=kvkprep-$RANDOM            # becomes https://$APP.azurewebsites.net

# 1. Resource group + container registry, and build the image in Azure
az group create -n $RG -l $LOC
az acr create -g $RG -n $ACR --sku Basic
az acr build -r $ACR -t kvkprep:latest .

# 2. Linux App Service plan + web app (B1 is the smallest plan with 'Always On')
az appservice plan create -g $RG -n $PLAN --is-linux --sku B1
az webapp create -g $RG -p $PLAN -n $APP --container-image-name $ACR.azurecr.io/kvkprep:latest

# 3. Pull the image with a managed identity (no registry password needed)
PID=$(az webapp identity assign -g $RG -n $APP --query principalId -o tsv)
ACR_ID=$(az acr show -g $RG -n $ACR --query id -o tsv)
az role assignment create --assignee $PID --scope $ACR_ID --role AcrPull
az acr config authentication-as-arm update -r $ACR --status enabled
az webapp config set -g $RG -n $APP --generic-configurations '{"acrUseManagedIdentityCreds": true}'

# 4. Settings
az webapp config appsettings set -g $RG -n $APP --settings \
  WEBSITES_PORT=5000 \
  WEBSITES_ENABLE_APP_SERVICE_STORAGE=true \
  DATA_DIR=/home/data \
  DATABASE_PATH=/home/data/planner.db \
  SQLITE_JOURNAL_MODE=DELETE \
  WEB_CONCURRENCY=1 \
  GUNICORN_THREADS=4 \
  SESSION_COOKIE_SECURE=true \
  SECRET_KEY="$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" \
  ADMIN_PASSWORD="<choose-a-long-password>"

# Optional: set MIGHTPULSE_API_KEY (player name/avatar lookup) separately, so it stays out of your shell history:
#   Portal → App Service → Settings → Environment variables → + Add

az webapp update -g $RG -n $APP --https-only true
az webapp config set -g $RG -n $APP --always-on true
az webapp restart -g $RG -n $APP
```

The main admin account `admin` logs in at `/admin` with `ADMIN_PASSWORD` (to look it up or change it: Portal → App Service → *Environment variables*) and can add a login for every other admin on the admin page.
Do not change `SECRET_KEY` afterwards: all player PINs and logins depend on it.

## Rolling out a new version

```bash
az acr build -r $ACR -t kvkprep:latest .
az webapp restart -g $RG -n $APP
```

The data in `/home/data` stays where it is.

## Check

```bash
az webapp log config -g $RG -n $APP --docker-container-logging filesystem
az webapp log tail -g $RG -n $APP
```

- The log must **not** contain a line `WARNING: ... DATA_DIR ... must be under /home`.
- `NOTE: cannot hand /home/data to appuser ... running as root` is normal on App Service.
- Test: sign up a player, run `az webapp restart`, and see whether the registration is still there.

## Important

- **Do not scale out** (instance count = 1). SQLite on a network share with several instances can damage the database.
- **Bringing existing data along** (for example from Railway): put `planner.db` in `/home/data/` through Kudu
  (`https://$APP.scm.azurewebsites.net` → Debug console) and restart.
  A WAL database is converted automatically at the first start.
- **Backup**: download `/home/data/planner.db` regularly through Kudu, or use App Service Backup
  if your plan supports it.
- If the app gets busier or you want several instances: move to Azure Database for PostgreSQL;
  that needs a change in `app/database.py`.
