// The whole web UI in one file.
// Left side: start a run and see the list of runs.
// Right side: details of the selected run.

import { useEffect, useState } from "react";
import { api } from "./api.js";

export default function App() {
  const [files, setFiles] = useState([]);
  const [workflows, setWorkflows] = useState({}); // { name: [step names] }
  const [runs, setRuns] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [error, setError] = useState(null);

  // Form values for a new run.
  const [workflow, setWorkflow] = useState("create_model");
  const [fileName, setFileName] = useState("");

  async function refreshRuns() {
    setRuns(await api.runs());
  }

  // Load files, workflows and runs once, when the page opens.
  useEffect(() => {
    (async () => {
      try {
        const f = await api.files();
        setFiles(f);
        setFileName(f[0] || "");
        setWorkflows(await api.workflows());
        await refreshRuns();
      } catch (e) {
        setError(String(e));
      }
    })();
  }, []);

  async function startRun() {
    try {
      const run = await api.createRun(workflow, fileName);
      await refreshRuns();
      setSelectedId(run.id);
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <div className="page">
      <header>
        <h1>Data Ingest Engine</h1>
        <span className="muted">Phase 1: CSV → Postgres raw, no model yet</span>
      </header>

      {error && (
        <div className="error" onClick={() => setError(null)}>
          {error} (click to hide)
        </div>
      )}

      <div className="columns">
        <section className="left">
          <h2>New run</h2>
          <label>
            Workflow
            <select value={workflow} onChange={(e) => setWorkflow(e.target.value)}>
              {Object.keys(workflows).map((w) => (
                <option key={w}>{w}</option>
              ))}
            </select>
          </label>
          <label>
            File in landing zone
            <select value={fileName} onChange={(e) => setFileName(e.target.value)}>
              {files.map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
          </label>
          <button onClick={startRun} disabled={!fileName}>
            Start run
          </button>

          <h2>Runs</h2>
          <ul className="runs">
            {runs.map((r) => (
              <li
                key={r.id}
                className={r.id === selectedId ? "selected" : ""}
                onClick={() => setSelectedId(r.id)}
              >
                <b>#{r.id}</b> {r.file_name}
                <StatusBadge status={r.status} />
              </li>
            ))}
          </ul>
        </section>

        <section className="right">
          {selectedId ? (
            <RunDetails
              runId={selectedId}
              steps={workflows}
              onChange={refreshRuns}
              onError={(e) => setError(String(e))}
            />
          ) : (
            <p className="muted">Start a run or pick one from the list.</p>
          )}
        </section>
      </div>
    </div>
  );
}

function StatusBadge({ status }) {
  return <span className={`badge ${status}`}>{status}</span>;
}

// Details of one run: steps, buttons, question, history, data preview.
function RunDetails({ runId, steps, onChange, onError }) {
  const [data, setData] = useState(null); // { run, events }
  const [preview, setPreview] = useState([]);

  async function reload() {
    const d = await api.run(runId);
    setData(d);
    setPreview(await api.preview(runId));
  }

  useEffect(() => {
    reload().catch(onError);
  }, [runId]);

  // Do an action, then reload this run and the run list.
  async function act(fn) {
    try {
      await fn();
      await reload();
      await onChange();
    } catch (e) {
      onError(e);
    }
  }

  if (!data) return <p>Loading…</p>;
  const { run, events } = data;
  const stepNames = steps[run.workflow] || [];

  return (
    <div>
      <h2>
        Run #{run.id}: {run.file_name} <StatusBadge status={run.status} />
      </h2>

      {/* The steps of the workflow, with a mark for each one. */}
      <ol className="steps">
        {stepNames.map((name, i) => {
          let mark = "·"; // not started
          if (i < run.step_index) mark = "✓"; // finished
          else if (i === run.step_index && run.status !== "done") mark = "▶"; // current
          return (
            <li key={name} className={i === run.step_index ? "current" : ""}>
              <span className="mark">{mark}</span> {name}
              {i === run.step_index && run.attempts > 0 && (
                <span className="muted"> (failed tries: {run.attempts}/3)</span>
              )}
            </li>
          );
        })}
      </ol>

      {run.status === "running" && (
        <div className="buttons">
          <button onClick={() => act(() => api.advance(run.id))}>Next step</button>
          <button onClick={() => act(() => api.runAll(run.id))}>Run to the end</button>
        </div>
      )}

      {run.status === "waiting_for_human" && (
        <div className="question">
          <p>
            <b>Question for you:</b> {run.question}
          </p>
          <button onClick={() => act(() => api.answer(run.id, "retry"))}>Retry</button>
          <button onClick={() => act(() => api.answer(run.id, "cancel"))}>Cancel</button>
        </div>
      )}

      <h3>History</h3>
      <table>
        <thead>
          <tr>
            <th>Step</th>
            <th>Try</th>
            <th>Result</th>
            <th>Message</th>
          </tr>
        </thead>
        <tbody>
          {events.map((e, i) => (
            <tr key={i}>
              <td>{e.step_name}</td>
              <td>{e.attempt}</td>
              <td>{e.ok ? "✓ passed" : "✗ failed"}</td>
              <td>{e.message}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {preview.length > 0 && (
        <>
          <h3>Data in {run.artifacts.load_raw.raw_table}</h3>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  {Object.keys(preview[0]).map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {preview.map((row, i) => (
                  <tr key={i}>
                    {Object.values(row).map((v, j) => (
                      <td key={j}>{v === null ? <i className="muted">null</i> : String(v)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <h3>Saved state (artifacts)</h3>
      <pre>{JSON.stringify(run.artifacts, null, 2)}</pre>
    </div>
  );
}
