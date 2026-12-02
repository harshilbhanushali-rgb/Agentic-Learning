#!/usr/bin/env python3
"""Run THIS checkout's Ask Naren on 127.0.0.1:8787 against the STAGING RDS Brain (Naren +
Prateek + Paul), on the operator's personal gateway key -- so a test never spends the
production key's 8-in-flight budget. Both secrets are read from their git-ignored files
into this process only, never put on a command line:

  ../coder-pets-tray/.env.rds   RDS_SERVICE_URL  (staging's read-only ask_naren_service login)
  Brain/.env.personal           LLM_GATEWAY_KEY  (the personal key; 100 requests per window)

    python ops/serve_staging_local.py          # from Brain/, with PYTHONPATH=$PWD
Then: ask-naren/audit/live_conversation/converse.py <conversations.json> <out.json>.
Stop it before running anything else on port 8787.
"""
import os
import runpy
import sys
from pathlib import Path

from dotenv import dotenv_values

BRAIN = Path(__file__).resolve().parent.parent
RDS_ENV = BRAIN.parent.parent / "coder-pets-tray" / ".env.rds"
if not RDS_ENV.exists():                     # run from a worktree beside the main checkout
    RDS_ENV = BRAIN.parent.parent.parent / "coder-pets-tray" / ".env.rds"

os.environ["DATABASE_URL"] = dotenv_values(RDS_ENV)["RDS_SERVICE_URL"]
os.environ["LLM_GATEWAY_KEY"] = dotenv_values(BRAIN / ".env.personal")["LLM_GATEWAY_KEY"]
os.chdir(BRAIN)
sys.path.insert(0, str(BRAIN))
sys.argv = ["ops/serve_ask_naren.py"] + sys.argv[1:]
runpy.run_path(str(BRAIN / "ops" / "serve_ask_naren.py"), run_name="__main__")
