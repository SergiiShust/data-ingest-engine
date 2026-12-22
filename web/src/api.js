// Small helpers to call the engine API. All calls go to /api/...

async function call(method, path, body) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(`${response.status}: ${text}`);
  }
  return response.json();
}

export const api = {
  files: () => call("GET", "/files"),
  workflows: () => call("GET", "/workflows"),
  runs: () => call("GET", "/runs"),
  run: (id) => call("GET", `/runs/${id}`),
  createRun: (workflow, fileName) =>
    call("POST", "/runs", { workflow, file_name: fileName }),
  advance: (id) => call("POST", `/runs/${id}/advance`),
  runAll: (id) => call("POST", `/runs/${id}/run`),
  answer: (id, action, comment) =>
    call("POST", `/runs/${id}/answer`, { action, comment }),
  preview: (id, layer = "raw") => call("GET", `/runs/${id}/preview?layer=${layer}`),
};
