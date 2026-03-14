#!/bin/bash
set -e

sudo cp /home/igor/projects/mcp-cml-lab/mcp-cml-lab.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mcp-cml-lab
sudo systemctl status mcp-cml-lab
