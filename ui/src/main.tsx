import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { TimelineSequence } from "react-timeline-sequence";
import "react-timeline-sequence/styles.css";
import { demo, validateSnapshot, type ProjectSnapshot } from "./snapshot";
import "./styles.css";

declare global {
  interface Window { tunemovesLoadProject?: (value: unknown) => boolean }
}

let initialSnapshot: unknown;
window.tunemovesLoadProject = (value) => { initialSnapshot = value; return true; };

function App() {
  const [project, setProject] = useState<ProjectSnapshot>(demo);
  const [audio, setAudio] = useState<{ url: string; name: string } | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("Original demo notes. Open a project in the desktop File menu, or load a timeline snapshot here.");
  const jsonInput = useRef<HTMLInputElement>(null);
  const audioInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    window.tunemovesLoadProject = (value) => {
      try {
        const snapshot = validateSnapshot(value);
        setProject(snapshot);
        setAudio(null);
        setError("");
        setNotice("Project loaded. Note editing and instrument playback are planned; local audio can be auditioned below.");
        return true;
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : "Invalid snapshot.");
        return false;
      }
    };
    if (initialSnapshot !== undefined) {
      window.tunemovesLoadProject(initialSnapshot);
      initialSnapshot = undefined;
    }
    return () => { delete window.tunemovesLoadProject; };
  }, []);

  useEffect(() => () => { if (audio) URL.revokeObjectURL(audio.url); }, [audio]);

  async function openSnapshot(file: File | undefined) {
    if (!file) return;
    if (file.size > 16 * 1024 * 1024) { setError("Snapshot exceeds the 16 MiB preview limit."); return; }
    try { window.tunemovesLoadProject?.(JSON.parse(await file.text())); }
    catch { setError("Cannot read this file as a timeline snapshot JSON. Export a snapshot using TuneMoves first."); }
  }

  function saveSnapshot() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(project, null, 2) + "\n"], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url; a.download = "tunemoves-timeline.json"; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const count = project.lanes.reduce((sum, lane) => sum + lane.content.items.length, 0);
  return <div className="app-shell">
    <header className="app-header">
      <div className="brand"><span className="brand-mark" aria-hidden="true"><i/><i/><i/><i/></span><div><strong>TuneMoves</strong><span>PART OF DANCEFLOW</span></div></div>
      <span className="stage"><span/> Foundation preview</span>
    </header>
    <main>
      <section className="workspace-heading">
        <div><p className="eyebrow">COMPOSITION WORKSPACE</p><h1>{project.title || "Untitled"}</h1><p className="subtitle">Your notes, performances and sound. One musical project.</p></div>
        <div className="toolbar">
          <button onClick={() => jsonInput.current?.click()}>Open snapshot</button>
          <button onClick={saveSnapshot}>Save snapshot</button>
          <button className="primary" onClick={() => audioInput.current?.click()}>Open audio</button>
        </div>
      </section>
      <input ref={jsonInput} type="file" accept=".json,application/json" hidden onChange={(event) => { void openSnapshot(event.target.files?.[0]); event.target.value = ""; }} />
      <input ref={audioInput} type="file" accept="audio/*,.wav,.flac,.mp3,.ogg,.m4a" hidden onChange={(event) => {
        const file = event.target.files?.[0];
        if (file) { setAudio({ url: URL.createObjectURL(file), name: file.name }); setError(""); setNotice("Auditioning the selected local audio file. It is not automatically synchronized or saved in the project."); }
        event.target.value = "";
      }} />
      <section className="project-stats" aria-label="Project summary">
        <div><span>TRACKS</span><strong>{project.lanes.length.toString().padStart(2, "0")}</strong></div>
        <div><span>NOTES</span><strong>{count}</strong></div>
        <div><span>LENGTH</span><strong>{project.duration_seconds.toFixed(2)}<small> seconds</small></strong></div>
        <div><span>REVISION</span><strong>{project.revision}</strong></div>
      </section>
      {error && <div role="alert" className="error">{error}</div>}
      <section className="timeline-card" aria-label="Musical timeline preview">
        <div className="timeline-card-heading"><div><span className="eyebrow">ARRANGEMENT</span><h2>Make room for the next idea</h2></div><span className="view-label">Read-only note view</span></div>
        <TimelineSequence key={`${project.project_id}:${project.revision}:${audio?.url ?? "none"}`} audioSrc={audio?.url ?? ""} lanes={project.lanes} grid={project.grid} duration={Math.max(project.duration_seconds, 1)} title={project.title} subtitle={audio ? `Local audition: ${audio.name}` : "Open an audio file to use playback. MIDI notes are visual only in this preview."} labelWidth={150} laneControls wheelNavigation followPlayheadByDefault={false} onPlaybackError={() => setError(audio ? "This audio file could not be played by the embedded browser. Try a PCM WAV file." : "Open a local audio file first. Instrument playback is a later milestone.")} />
      </section>
      <p className="notice" role="status">{notice}</p>
      <section className="scope-grid">
        <article><span className="scope-number">01</span><div><h3>Project foundation</h3><p>Use the desktop File menu or command line for project saves and MIDI import/export. A snapshot contains display data only.</p></div></article>
        <article><span className="scope-number">02</span><div><h3>Next: edit and perform</h3><p>Note editing, instrument assignment and native live transport are planned. This view reuses the existing DanceFlow timeline.</p></div></article>
      </section>
    </main>
    <footer className="app-footer"><span>TuneMoves · 0.1 foundation</span><span>Local files stay on this device</span></footer>
  </div>;
}

createRoot(document.getElementById("root")!).render(<App />);
