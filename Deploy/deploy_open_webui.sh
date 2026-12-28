#!/bin/bash
set -euo pipefail

# docker stop pipelines
# docker rm pipelines
# docker rmi 4bcc7f778d03 
# docker run -d -p 9099:9099 --add-host=host.docker.internal:host-gateway -v pipelines:/app/pipelines --name pipelines --restart always ghcr.io/open-webui/pipelines:main

source "$(dirname "${BASH_SOURCE[0]}")/replace_container.sh"

#docker volume rm open-webui
replace_container open-webui ghcr.io/open-webui/open-webui:main \
  -p 3000:8080 \
  --add-host=host.docker.internal:host-gateway \
  -v open-webui:/app/backend/data \
  --restart always
