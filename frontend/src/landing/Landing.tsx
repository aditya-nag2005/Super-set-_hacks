import { useEffect } from "react";
import Mark from "../components/Mark";
import DotField from "./DotField";
import Features from "./Features";
import Intake from "./Intake";
import Story from "./Story";
import { ClosedLoop, Coverage, Workflow } from "./Workflow";
import "./landing.css";

const jump = (id: string) => () => {
  const el = document.getElementById(id);
  el?.scrollIntoView({ block: id === "scan" ? "center" : "start" });
  if (id === "scan") el?.querySelector("input")?.focus({ preventScroll: true });
};

const PROMISES = [
  ["Never merges for you", "Darwin opens a pull request. A person on your team reads it and decides."],
  ["Not a general-purpose coding agent", "Repairs follow a small set of constrained strategies and may only touch the agent's own tool code."],
  ["Keeps some tests secret", "Held-out tests are never shown to the model that writes the fix, so it cannot study for the exam."],
  ["Uses synthetic data", "Tests are run with invented customers, not your real ones."],
  ["Masks values on screen", "The dashboard shows which fields leaked and hides what was in them."],
];

const FAQ = [
  ["What do I need to start?", "A link to your agent's GitHub repository. Uploading your privacy, security or compliance policies is optional and makes the crash tests specific to your organization."],
  ["Does a passed crash test mean my agent is compliant?", "No. Darwin tests your agent against your company's privacy and compliance policies. Passing is evidence of how the agent behaved under the tests that ran, including held-out ones. It is not a legal compliance certification."],
  ["How do uploaded policies change the tests?", "They shape which edge cases are generated, how answers are judged, and the context for diagnosis and repair. Darwin's built-in deterministic checks still run on every test."],
  ["Will it change my code without asking?", "No. Patches are tried on a copy. Your branch changes only if you merge the pull request."],
  ["Can I try it without a repository?", "Yes. Choose “Try the sample agent” to crash-test the demo banking agent."],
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
          <button onClick={jump("workflow")}>How it works</button>
          <button onClick={jump("coverage")}>What it tests</button>
          <button onClick={jump("features")}>Your policies</button>
          <button onClick={jump("trust")}>Safeguards</button>
          <button onClick={jump("faq")}>Questions</button>
        </nav>
        <a className="lp-btn lp-ghost" href="#/app">Open dashboard</a>
        <button className="lp-btn lp-solid" onClick={jump("scan")}>Crash-test an agent</button>
      </header>

      <main>
        <section className="lp-hero">
          <DotField />
          <div className="lp-hero-inner">
            <h1>
              <span><em>Crash-test</em> <em>your</em> <em>AI</em> <em>agents</em></span>{" "}
              <span className="lp-proof"><em>before</em> <em>production</em> <em>does.</em></span>
            </h1>
            <p>Darwin finds privacy, security, and compliance failures in enterprise AI agents, repairs them at the code level, and verifies the fix before opening a pull request.</p>
            <Intake />
          </div>
        </section>

        <Workflow />
        <Coverage />
        <Story />
        <Features />
        <ClosedLoop />

        <section id="trust" className="lp-section">
          <h2>What Darwin will not do</h2>
          <dl className="lp-promises">{PROMISES.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}</dl>
        </section>

        <section id="faq" className="lp-section lp-faq">
          <h2>Questions</h2>
          <div>{FAQ.map(([q, a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div>
        </section>

        <section className="lp-end">
          <h2>Find out where your agent breaks before your customers do.</h2>
          <button className="lp-btn lp-light" onClick={jump("scan")}>Crash-test an agent</button>
        </section>
      </main>

      <footer className="lp-footer"><span>Darwin</span><span>Crash-testing and repair for enterprise AI agents. Built for a hackathon.</span></footer>
    </div>
  );
}
