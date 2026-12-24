#!/bin/sh
# Recompila o CSS depois de mexer em classes nos templates (precisa de Node).
set -e
cd "$(dirname "$0")/.."
npx -y tailwindcss@3.4 -i app/dashboard/static/input.css -o app/dashboard/static/app.css --minify
printf '@tailwind base;\n@tailwind components;\n@tailwind utilities;\n' |
  npx -y tailwindcss@3.4 -i - -o app/dashboard/static/site.css --minify
