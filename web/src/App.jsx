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
        <span className="muted">CSV → raw → contract (AI + you) → dbt code (AI) → silver → git → knowledge graph + vectors</span>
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
  const [preview, setPreview] = useState([]); // first rows of the raw table
  const [silverPreview, setSilverPreview] = useState([]); // first rows of the silver table
  const [busy, setBusy] = useState(false); // true while the engine works (AI steps take minutes)
  const [comment, setComment] = useState(""); // the human's comment on a human step
  const [openStep, setOpenStep] = useState(null); // the step whose result is shown

  async function reload() {
    const d = await api.run(runId);
    setData(d);
    setPreview(await api.preview(runId));
    setSilverPreview(await api.preview(runId, "silver"));
    return d;
  }

  // When you pick a run: if it is done, show the result of its last step
  // (for create_model: the generated code). Otherwise show nothing open.
  useEffect(() => {
    setOpenStep(null);
    reload()
      .then((d) => {
        // Use the workflow's step order. (Postgres JSONB does not keep the order of keys.)
        const names = (steps[d.run.workflow] || []).map((s) => s.name);
        const finished = names.filter((n) => n in d.run.artifacts);
        if (d.run.status === "done" && finished.length) setOpenStep(finished[finished.length - 1]);
      })
      .catch(onError);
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

  return (
    <div>
      <h2>
        Run #{run.id}: {run.file_name} <StatusBadge status={run.status} />
      </h2>

      {/* The steps of the workflow, with a mark for each one.
          Click a step that has a result to see what it made. */}
      <ol className="steps">
        {stepList.map(({ name, who }, i) => {
          let mark = "·"; // not started
          if (i < run.step_index) mark = "✓"; // finished
          else if (i === run.step_index && run.status !== "done") mark = "▶"; // current
          const hasResult = name in run.artifacts;
          const isOpen = openStep === name;
          return (
            <li key={name} className={i === run.step_index ? "current" : ""}>
              <span
                className={hasResult ? "step-name clickable" : "step-name"}
                onClick={() => hasResult && setOpenStep(isOpen ? null : name)}
              >
                <span className="mark">{mark}</span> {name}
                {who !== "code" && <span className="muted"> ({who})</span>}
                {hasResult && <span className="muted"> {isOpen ? "▾ hide" : "▸ show result"}</span>}
              </span>
              {i === run.step_index && run.attempts > 0 && (
                <span className="muted"> (failed tries: {run.attempts}/3)</span>
              )}
              {isOpen && (
                <div className="step-result">
                  <StepResult
                    name={name}
                    run={run}
                    events={events}
                    preview={preview}
                    silverPreview={silverPreview}
                  />
                </div>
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
          <AgentReply text={agentReply} />
          <pre>{contract}</pre>
          <details>
            <summary>The data the agent used (profile of the CSV file)</summary>
            <ProfileTable profile={run.artifacts.profile_source} />
          </details>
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

      {/* The raw saved state, exactly as in the database. For debugging. */}
      <details>
        <summary>Saved state (artifacts, raw JSON)</summary>
        <pre>{JSON.stringify(run.artifacts, null, 2)}</pre>
      </details>
    </div>
  );
}

// What one finished step made, in a form people can read.
// Every step's result is in run.artifacts[step name].
function StepResult({ name, run, events, preview, silverPreview }) {
  const result = run.artifacts[name];
  const table = run.artifacts.profile_source?.table_name;
  // The check's message from the last try of this step, for example "dbt parse OK".
  const lastEvent = [...events].reverse().find((e) => e.step_name === name);

  let body;
  if (name === "pick_file") {
    body = (
      <p>
        {result.file_path}, {result.size_bytes} bytes
      </p>
    );
  } else if (name === "profile_source") {
    body = <ProfileTable profile={result} />;
  } else if (name === "load_raw") {
    body = (
      <>
        <p>
          {result.rows_loaded} rows in <code>{result.raw_table}</code>. The first 20:
        </p>
        <DataTable rows={preview} />
      </>
    );
  } else if (name === "write_contract") {
    body = (
      <>
        <AgentReply text={result.agent_reply} />
        <FileView name={result.contract_path} text={result.contract_yaml} />
      </>
    );
  } else if (name === "approve_contract") {
    body = (
      <>
        <p>{result.approved ? "✓ Approved by you." : "Not approved yet."}</p>
        {result.comments?.length > 0 && (
          <ol className="comments">
            {result.comments.map((c, i) => (
              <li key={i}>
                <span className="muted">You asked:</span> {c}
              </li>
            ))}
          </ol>
        )}
      </>
    );
  } else if (name === "generate_code") {
    body = (
      <>
        <AgentReply text={result.agent_reply} />
        <FileView name={`${result.folder}/models/${table}.sql`} text={result.model_sql} />
        <FileView name={`${result.folder}/models/schema.yml`} text={result.schema_yml} />
        <p className="muted">
          The engine also wrote dbt_project.yml, profiles.yml and models/sources.yml in the
          same folder.
        </p>
      </>
    );
  } else if (name === "run_pipeline") {
    body = (
      <>
        <p>
          dbt built <code>{result.silver_table}</code> (exit code {result.exit_code}). Models and
          tests:
        </p>
        <ul>
          {result.nodes.map((n) => (
            <li key={n.name}>
              {["success", "pass"].includes(n.status) ? "✓" : "✗"} {n.name}{" "}
              <span className="muted">({n.status})</span>
            </li>
          ))}
        </ul>
        <p>The first 20 rows, now with real types:</p>
        <DataTable rows={silverPreview} />
        <FileView name="dbt build (last lines)" text={result.log_tail} />
      </>
    );
  } else if (name === "publish") {
    body = (
      <>
        <p>
          Commit <code>{result.commit.slice(0, 8)}</code> on branch <code>{result.branch}</code>{" "}
          in the repo <code>{result.repo}</code> (on your computer: <code>generated-repo/</code>).
        </p>
        <FileView name="Files in the commit" text={result.files.join("\n") || "(no changes)"} />
      </>
    );
  } else if (name === "harvest_metadata") {
    body = (
      <>
        <p>
          Info card written to <code>{result.card_path}</code>.
        </p>
        <FileView name="info_card.yml" text={result.card_yaml} />
      </>
    );
  } else if (name === "build_knowledge") {
    body = (
      <>
        <p>
          Knowledge graph updated for <code>{result.table}</code>:
        </p>
        <ul>
          <li>{result.nodes_created} new nodes (entity, tables, columns, layers)</li>
          <li>{result.edges_created} new edges (IN_LAYER, HAS_COLUMN, MAPS_TO, DERIVES_FROM)</li>
        </ul>
        <p className="muted">
          See the graph at <a href="http://localhost:7474" target="_blank" rel="noreferrer">localhost:7474</a> —
          try: <code>MATCH (n) RETURN n</code>
        </p>
      </>
    );
  } else if (name === "build_vectors") {
    body = (
      <>
        <p>
          Vector index updated for <code>{result.table}</code>: {result.points_upserted} points
          (1 for the table + 1 per column).
        </p>
        <p className="muted">
          See the vectors at{" "}
          <a href="http://localhost:6333/dashboard" target="_blank" rel="noreferrer">localhost:6333/dashboard</a>.
          Search the catalog at{" "}
          <a href="http://localhost:9000/docs" target="_blank" rel="noreferrer">localhost:9000/docs</a>.
        </p>
      </>
    );
  } else {
    body = <pre>{JSON.stringify(result, null, 2)}</pre>;
  }

  return (
    <>
      {lastEvent && (
        <p className="check">
          <b>Check:</b> {lastEvent.ok ? "✓" : "✗"} {lastEvent.message}
        </p>
      )}
      {body}
    </>
  );
}

// One generated file: its path as a title, then its text.
function FileView({ name, text }) {
  return (
    <div className="file">
      <div className="file-name">{name}</div>
      <pre>{text ?? "(file not written)"}</pre>
    </div>
  );
}

function AgentReply({ text }) {
  if (!text) return null;
  return (
    <div className="agent-reply">
      <span className="muted">Agent:</span> {text}
    </div>
  );
}

// The profile of the CSV file: one row per column.
function ProfileTable({ profile }) {
  if (!profile) return null;
  return (
    <>
      <p>
        {profile.row_count} rows, {profile.columns.length} columns.
      </p>
      <table>
        <thead>
          <tr>
            <th>Column in CSV</th>
            <th>Column name</th>
            <th>Guessed type</th>
            <th>Empty values</th>
            <th>Example</th>
          </tr>
        </thead>
        <tbody>
          {profile.columns.map((c) => (
            <tr key={c.column_name}>
              <td>{c.source_name}</td>
              <td>{c.column_name}</td>
              <td>{c.type}</td>
              <td>{c.empty_count}</td>
              <td>{c.example ?? <i className="muted">none</i>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

// Rows from the database as a table. null values are shown in grey.
function DataTable({ rows }) {
  if (!rows.length) return <p className="muted">No rows.</p>;
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {Object.keys(rows[0]).map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {Object.values(row).map((v, j) => (
                <td key={j}>{v === null ? <i className="muted">null</i> : String(v)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
