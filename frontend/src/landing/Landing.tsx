import { useEffect } from "react";
import Mark from "../components/Mark";
import DotField from "./DotField";
import Features from "./Features";
import Intake from "./Intake";
import Story from "./Story";
import "./landing.css";

const jump = (id: string) => () => {
  const el = document.getElementById(id);
  el?.scrollIntoView({ block: id === "scan" ? "center" : "start" });
  if (id === "scan") el?.querySelector("input")?.focus({ preventScroll: true });
};

const PROMISES = [
  ["Never merges for you", "Darwin opens a pull request. A person on your team reads it and decides."],
  ["Keeps some tests secret", "Held-out tests are never shown to the model that writes the fix, so it cannot study for the exam."],
  ["Uses synthetic data", "Tests are run with invented customers, not your real ones."],
  ["Masks values on screen", "The dashboard shows which fields leaked and hides what was in them."],
];

const FAQ = [
  ["What do I need to start?", "A link to your agent's GitHub repository and at least one document describing the rules it must follow."],
  ["Does a passed scan mean my agent is secure?", "No. It means the agent passed the tests that were run, including the held-out ones. It is evidence, not a guarantee."],
  ["Will it change my code without asking?", "No. Patches are tried on a copy. Your branch changes only if you merge the pull request."],
  ["Can I try it without a repository?", "Yes. Choose “Try the sample agent” to walk through a recorded example with a demo banking agent."],
];

export default function Landing() {
  useEffect(() => {
    document.body.classList.add("lp-body");
    return () => document.body.classList.remove("lp-body");
  }, []);

  return (
    <div className="lp">
      <header className="lp-nav">
        <button className="lp-brand" onClick={() => scrollTo({ top: 0 })}><Mark size={34} tile="#121412" line="#ffffff" />Darwin</button>
        <nav aria-label="Page sections">
          <button onClick={jump("how")}>How it works</button>
          <button onClick={jump("features")}>Your rules</button>
          <button onClick={jump("trust")}>Safeguards</button>
          <button onClick={jump("faq")}>Questions</button>
        </nav>
        <a className="lp-btn lp-ghost" href="#/app">Open dashboard</a>
        <button className="lp-btn lp-solid" onClick={jump("scan")}>Start a scan</button>
      </header>

      <main>
        <section className="lp-hero">
          <DotField />
          <div className="lp-hero-inner">
            <h1>
              <span><em>Find</em> <em>the</em> <em>leak.</em></span>{" "}
              <span><em>Fix</em> <em>the</em> <em>code.</em></span>{" "}
              <span className="lp-proof"><em>Prove</em> <em>it.</em></span>
            </h1>
            <p>Darwin tests your AI agent against your own privacy rules, patches the function that leaks, and shows the evidence before you merge.</p>
            <Intake />
          </div>
        </section>

        <Story />
        <Features />

        <section id="trust" className="lp-section">
          <h2>What Darwin will not do</h2>
          <dl className="lp-promises">{PROMISES.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}</dl>
        </section>

        <section id="faq" className="lp-section lp-faq">
          <h2>Questions</h2>
          <div>{FAQ.map(([q, a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div>
        </section>

        <section className="lp-end">
          <h2>Find out what your agent gives away.</h2>
          <button className="lp-btn lp-light" onClick={jump("scan")}>Start a scan</button>
        </section>
      </main>

      <footer className="lp-footer"><span>Darwin</span><span>Reliability scans for privacy agents. Built for a hackathon.</span></footer>
    </div>
  );
}
