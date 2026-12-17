"use client";

import { useEffect, useRef, useState } from "react";
import { EmailBody } from "@/components/EmailBody";
import { RichText } from "@/components/RichText";
import { api, type Account, type Email, type ThreadSummary } from "@/lib/api";

export default function InboxPage() {
  const initialTarget = useRef<{ accountId: string; threadId: string; emailId: string } | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [accountId, setAccountId] = useState("");
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [threadId, setThreadId] = useState("");
  const [emails, setEmails] = useState<Email[]>([]);
  const [summary, setSummary] = useState("");
  const [emailSummaries, setEmailSummaries] = useState<Record<string, string>>({});
  const [draft, setDraft] = useState("");
  const [tone, setTone] = useState("professional");
  const [length, setLength] = useState("short");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [accountsLoading, setAccountsLoading] = useState(true);
  const [threadsLoading, setThreadsLoading] = useState(false);
  const [threadLoading, setThreadLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshStatus, setRefreshStatus] = useState("");
  const [hasMoreThreads, setHasMoreThreads] = useState(false);
  const [referencedEmailId, setReferencedEmailId] = useState("");

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    initialTarget.current = {
      accountId: params.get("account") ?? "",
      threadId: params.get("thread") ?? "",
      emailId: params.get("email") ?? "",
    };
    api.accounts().then((a) => {
      setAccounts(a);
      const requestedAccount = a.find((account) => account.id === initialTarget.current?.accountId);
      if (requestedAccount) setAccountId(requestedAccount.id);
      else if (a[0]) setAccountId(a[0].id);
    }).catch((e) => setError(e.message)).finally(() => setAccountsLoading(false));
  }, []);

  useEffect(() => {
    if (!accountId) return;
    const target = initialTarget.current?.accountId === accountId ? initialTarget.current : null;
    setThreadId(target?.threadId ?? "");
    setReferencedEmailId(target?.emailId ?? "");
    initialTarget.current = null;
    setThreads([]);
    setRefreshStatus("");
    setThreadsLoading(true);
    setError("");
    api.threads(accountId).then((rows) => {
      setThreads(rows);
      setHasMoreThreads(rows.length === 50);
    }).catch((e) => setError(e.message)).finally(() => setThreadsLoading(false));
  }, [accountId]);

  useEffect(() => {
    if (!referencedEmailId || threadLoading || emails.length === 0) return;
    document.getElementById(`email-${referencedEmailId}`)?.scrollIntoView({
      behavior: "smooth",
      block: "center",
    });
  }, [emails, referencedEmailId, threadLoading]);

  function selectThread(selectedThreadId: string) {
    setReferencedEmailId("");
    setThreadId(selectedThreadId);
  }

  useEffect(() => {
    if (!threadId) return;
    setDraft("");
    setNotice("");
    setThreadLoading(true);
    api.thread(accountId, threadId).then((t) => {
      setEmails(t.emails);
      setSummary(t.summary?.content ?? "");
    }).catch((e) => setError(e.message)).finally(() => setThreadLoading(false));
  }, [accountId, threadId]);

  async function run(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  async function loadMoreThreads() {
    const cursor = threads.at(-1)?.sent_at;
    if (!cursor) {
      setHasMoreThreads(false);
      return;
    }
    setThreadsLoading(true);
    setError("");
    try {
      const rows = await api.threads(accountId, cursor);
      setThreads((current) => [...current, ...rows]);
      setHasMoreThreads(rows.length === 50);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setThreadsLoading(false);
    }
  }

  async function refreshInbox() {
    setRefreshing(true);
    setRefreshStatus("");
    setError("");
    try {
      const { queued } = await api.syncAccount(accountId);
      setRefreshStatus(
        queued
          ? `Queued ${queued} email${queued === 1 ? "" : "s"} for indexing…`
          : "Checking inbox…",
      );
      for (let attempt = 0; attempt < 7; attempt += 1) {
        if (attempt > 0) await new Promise((resolve) => setTimeout(resolve, 1500));
        const rows = await api.threads(accountId);
        setThreads(rows);
        setHasMoreThreads(rows.length === 50);
        if (threadId) {
          const currentThread = await api.thread(accountId, threadId);
          setEmails(currentThread.emails);
          setSummary(currentThread.summary?.content ?? "");
        }
      }
      setRefreshStatus("Inbox refreshed. Initial sync or new mail may still be processing.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRefreshing(false);
    }
  }

  if (accountsLoading) {
    return <p className="muted" role="status">Loading your inbox…</p>;
  }

  if (accounts.length === 0) {
    return <p>No accounts yet. <a href="/accounts/">Connect Gmail</a> to get started.</p>;
  }

  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <label>Inbox</label>
        <details className="sync-limit">
          <summary
            aria-label="About inbox synchronization limits"
            title="About inbox synchronization limits"
          >
            i
          </summary>
          <div className="sync-limit-popover" role="note">
            <strong>Initial sync limit</strong>
            <span>
              Gmail backfill indexes up to 2,000 existing messages per connected account.
              New messages continue syncing automatically, but larger mailboxes may not be
              fully searchable.
            </span>
          </div>
        </details>
        <select value={accountId} disabled={refreshing} onChange={(e) => setAccountId(e.target.value)}>
          {accounts.map((a) => (
            <option key={a.id} value={a.id}>{a.email_address}</option>
          ))}
        </select>
        <button
          type="button"
          onClick={refreshInbox}
          disabled={refreshing || threadsLoading || threadLoading}
          aria-label="Refresh inbox"
        >
          {refreshing ? "Refreshing…" : "↻ Refresh inbox"}
        </button>
        {refreshStatus && <span className="muted" role="status">{refreshStatus}</span>}
      </div>
      {error && <p className="error">{error}</p>}
      <div className="split">
        <ul className="list">
          {threads.map((t) => (
            <li key={t.thread_id} className={t.thread_id === threadId ? "active" : ""}
                onClick={() => selectThread(t.thread_id)}>
              <div><strong>{t.subject || "(no subject)"}</strong></div>
              <div className="muted">{t.sender}</div>
              <div className="muted">{t.snippet}</div>
            </li>
          ))}
          {threads.length === 0 && !threadsLoading && (
            <li className="muted">No emails indexed yet. Use Refresh inbox to check Gmail.</li>
          )}
          {threadsLoading && threads.length === 0 && <li className="muted" role="status">Loading emails…</li>}
          {hasMoreThreads && (
            <li className="list-action">
              <button type="button" disabled={threadsLoading} onClick={loadMoreThreads}>
                {threadsLoading ? "Loading…" : "Load more"}
              </button>
            </li>
          )}
        </ul>

        {threadId && (
          <section>
            {threadLoading && <p className="muted" role="status">Loading conversation…</p>}
            {!threadLoading && (
              <>
            <div className="panel">
              <div className="row">
                <button disabled={!!busy} onClick={() => run("summary", async () =>
                  setSummary((await api.summarize(accountId, threadId)).content))}>
                  {busy === "summary" ? "Summarizing…" : "Summarize"}
                </button>
                <button disabled={!!busy} onClick={() => run("actions", async () => {
                  const items = await api.extractActionItems(accountId, threadId);
                  setNotice(`${items.length} action item${items.length === 1 ? "" : "s"} added to your checklist.`);
                })}>
                  {busy === "actions" ? "Extracting…" : "Extract action items"}
                </button>
                <select value={tone} onChange={(e) => setTone(e.target.value)}>
                  {["professional", "friendly", "concise", "formal"].map((t) => <option key={t}>{t}</option>)}
                </select>
                <select value={length} onChange={(e) => setLength(e.target.value)}>
                  {["short", "medium", "long"].map((l) => <option key={l}>{l}</option>)}
                </select>
                <button disabled={!!busy} onClick={() => run("draft", async () =>
                  setDraft((await api.draft(accountId, threadId, tone, length)).content))}>
                  {busy === "draft" ? "Drafting…" : "Draft reply"}
                </button>
              </div>
            </div>
            {notice && <p className="notice" role="status">{notice}</p>}
            {summary && (
              <div className="panel">
                <h2 className="panel-title">Summary</h2>
                <RichText>{summary}</RichText>
              </div>
            )}
            {draft && (
              <div className="panel">
                <div className="row draft-header">
                  <strong>Draft reply</strong>
                  <button type="button" className="remove-button" onClick={() => setDraft("")}>
                    Remove draft
                  </button>
                </div>
                <textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={10} style={{ width: "100%" }} />
              </div>
            )}
            {emails.map((m) => (
              <article
                key={m.id}
                id={`email-${m.id}`}
                className={`email${m.id === referencedEmailId ? " referenced-email" : ""}`}
              >
                <div><strong>{m.sender}</strong> <span className="muted">{m.sent_at && new Date(m.sent_at).toLocaleString()}</span></div>
                <div className="muted">{m.subject}</div>
                {emails.length > 1 && !emailSummaries[m.id] && (
                  <button type="button" className="email-summary-button" disabled={!!busy}
                          onClick={() => run(`email-${m.id}`, async () => {
                            const { content } = await api.summarizeEmail(accountId, threadId, m.id);
                            setEmailSummaries((current) => ({ ...current, [m.id]: content }));
                          })}>
                    {busy === `email-${m.id}` ? "Summarizing…" : "Summarize this email"}
                  </button>
                )}
                {emailSummaries[m.id] && (
                  <div className="panel email-summary"><RichText>{emailSummaries[m.id]}</RichText></div>
                )}
                <EmailBody html={m.html_body} text={m.body} title={m.subject || "Email message"} />
                {m.attachments.length > 0 && <div className="muted">Attachments: {m.attachments.join(", ")}</div>}
              </article>
            ))}
              </>
            )}
          </section>
        )}
      </div>
    </>
  );
}
