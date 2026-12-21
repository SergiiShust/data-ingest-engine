# OpenCode: the AI coding agent. It runs as a small HTTP server.
# The engine sends it a task ("write contract.yml in this folder"),
# OpenCode calls Claude, writes the files, and answers when it is done.
FROM node:22-slim

# Pin the version, so the HTTP API does not change under us.
RUN npm install -g opencode-ai@1.19.6

# The generated files go here (the output/ folder on your Mac).
WORKDIR /output

# 0.0.0.0 = accept calls from other containers (the engine), not only from itself.
CMD ["opencode", "serve", "--hostname", "0.0.0.0", "--port", "4096"]
