# Keep the HTTP server independent from OSWorld's setup-launch process.
nohup python server.py >/tmp/osworld_mcp_server.log 2>&1 &
