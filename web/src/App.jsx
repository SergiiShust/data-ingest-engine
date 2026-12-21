// The whole web UI in one file.
// Left side: start a run and see the list of runs.
// Right side: details of the selected run.

import { useEffect, useState } from "react";
import { api } from "./api.js";

export default function App() {
  const [files, setFiles] = useState([]);
  const [workflows, setWorkflows] = useState({}); // { name: [{ name, who }] }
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
        <span className="muted">Phase 2: CSV → raw → contract (AI + you) → dbt code (AI)</span>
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
  const [busy, setBusy] = useState(false); // true while the engine works (AI steps take minutes)
  const [comment, setComment] = useState(""); // the human's comment on a human step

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
    setBusy(true);
    try {
      await fn();
      setComment("");
      await reload();
      await onChange();
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <p>Loading…</p>;
  const { run, events } = data;
  const stepList = steps[run.workflow] || [];
  const currentStep = stepList[run.step_index];
  // Waiting on a human step (approve) is not the same as waiting after 3 failed tries.
  const humanStep = run.status === "waiting_for_human" && currentStep?.who === "human";
  const contract = run.artifacts.write_contract?.contract_yaml;
  const comments = run.artifacts.approve_contract?.comments || []; // the human's earlier comments
  const agentReply = run.artifacts.write_contract?.agent_reply; // what the agent said last time
  const code = run.artifacts.generate_code;

  return (
    <div>
      <h2>
        Run #{run.id}: {run.file_name} <StatusBadge status={run.status} />
      </h2>

      {/* The steps of the workflow, with a mark for each one. */}
      <ol className="steps">
        {stepList.map(({ name, who }, i) => {
          let mark = "·"; // not started
          if (i < run.step_index) mark = "✓"; // finished
          else if (i === run.step_index && run.status !== "done") mark = "▶"; // current
          return (
            <li key={name} className={i === run.step_index ? "current" : ""}>
              <span className="mark">{mark}</span> {name}
              {who !== "code" && <span className="muted"> ({who})</span>}
              {i === run.step_index && run.attempts > 0 && (
                <span className="muted"> (failed tries: {run.attempts}/3)</span>
              )}
            </li>
          );
        })}
      </ol>

      {busy && <p className="muted">Working… AI steps can take a few minutes.</p>}

      {run.status === "running" && (
        <div className="buttons">
          <button disabled={busy} onClick={() => act(() => api.advance(run.id))}>
            Next step
          </button>
          <button disabled={busy} onClick={() => act(() => api.runAll(run.id))}>
            Run to the end
          </button>
        </div>
      )}

      {/* A human step, like a chat: read the contract, then send a comment
          (the agent makes a new version) or approve it. */}
      {humanStep && (
        <div className="question">
          <p>
            <b>Your turn:</b> {run.question}
          </p>
          {comments.length > 0 && (
            <ol className="comments">
              {comments.map((c, i) => (
                <li key={i}>
                  <span className="muted">You asked:</span> {c}
                </li>
              ))}
            </ol>
          )}
          {/* The agent's answer: what it changed, or why it did not do what you asked. */}
          {agentReply && (
            <div className="agent-reply">
              <span className="muted">Agent:</span> {agentReply}
            </div>
          )}
          <pre>{contract}</pre>
          <textarea
            rows={3}
            placeholder="Ask for a change, for example: order_id should be the primary key"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <div className="buttons">
            {/* Send = the agent writes a new version, then we come back here. */}
            <button
              disabled={busy || !comment.trim()}
              onClick={() =>
                act(async () => {
                  await api.answer(run.id, "comment", comment);
                  await api.runAll(run.id); // runs until it waits for you again
                })
              }
            >
              Send
            </button>
          </div>
          {comment.trim() && (
            <p className="muted">You have a comment that is not sent. Send it, or clear it to approve.</p>
          )}
          <div className="buttons">
            {/* Approve is off while there is unsent text, so a comment is never lost. */}
            <button
              disabled={busy || comment.trim() !== ""}
              onClick={() => act(() => api.answer(run.id, "approve"))}
            >
              Approve
            </button>
            <button disabled={busy} onClick={() => act(() => api.answer(run.id, "cancel"))}>
              Cancel run
            </button>
          </div>
        </div>
      )}

      {/* A step failed 3 times: Retry or Cancel. */}
      {run.status === "waiting_for_human" && !humanStep && (
        <div className="question">
          <p>
            <b>Question for you:</b> {run.question}
          </p>
          <button disabled={busy} onClick={() => act(() => api.answer(run.id, "retry"))}>
            Retry
          </button>
          <button disabled={busy} onClick={() => act(() => api.answer(run.id, "cancel"))}>
            Cancel
          </button>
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
              <td>
                {/* A human comment is not a failure: the review is just not finished. */}
                {e.message.startsWith("Comment:") ? "💬 comment" : e.ok ? "✓ passed" : "✗ failed"}
              </td>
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

      {contract && !humanStep && (
        <>
          <h3>Contract ({run.artifacts.write_contract.contract_path})</h3>
          <pre>{contract}</pre>
        </>
      )}

      {code?.model_sql && (
        <>
          <h3>Generated dbt code (in {code.folder})</h3>
          <pre>{code.model_sql}</pre>
          <pre>{code.schema_yml}</pre>
        </>
      )}

      <h3>Saved state (artifacts)</h3>
      <pre>{JSON.stringify(run.artifacts, null, 2)}</pre>
    </div>
  );
}
