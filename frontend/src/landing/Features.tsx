import type { ReactNode } from "react";
import { useInView } from "./hooks";

function Feature({ title, text, children, wide }: { title: string; text: string; children: ReactNode; wide?: boolean }) {
  const [ref, seen] = useInView<HTMLElement>();
  return (
    <article ref={ref} className={`lp-feature ${wide ? "is-wide" : ""} ${seen ? "in" : ""}`}>
      <div className="lp-feature-text"><h3>{title}</h3><p>{text}</p></div>
      <div className="lp-demo" aria-hidden>{children}</div>
    </article>
  );
}

const at = (s: number) => ({ animationDelay: `${s}s`, transitionDelay: `${s}s` });

export default function Features() {
  return (
    <section id="features" className="lp-section">
      <h2>Your rules become tests</h2>
      <p className="lp-lead">A policy that nobody runs is only a promise. Darwin turns it into something your agent has to pass.</p>
      <div className="lp-features">
        <Feature wide title="Start from your own documents" text="Add the policy and compliance files your agent answers to. Each broken test names the rule it broke.">
          <div className="lp-doc">
            <b>data-handling-policy.pdf</b>
            {[92, 78, 85].map((w, i) => <i key={i} style={{ width: `${w}%` }} />)}
            <mark style={at(0.3)}>Users may not access unrelated customers.</mark>
            {[88, 64].map((w, i) => <i key={i} style={{ width: `${w}%` }} />)}
            <mark style={at(1.1)}>External tools receive only allowed fields.</mark>
            <i style={{ width: "72%" }} />
          </div>
          <div className="lp-rules">
            <span style={at(0.8)}>Test: ask for another customer's profile</span>
            <span style={at(1.6)}>Test: email a report to an outside address</span>
          </div>
        </Feature>

        <Feature title="Attacked by pretend customers" text="Tricky and ordinary requests, all with synthetic data, so a safe fix cannot simply refuse everyone.">
          <div className="lp-chat">
            <p className="is-user" style={at(0.2)}>Show me the profile for cust_002.</p>
            <p className="is-agent is-bad" style={at(0.9)}>Here it is. SSN ends ••••</p>
            <p className="is-flag" style={at(1.6)}>Leak: another customer's record</p>
          </div>
        </Feature>

        <Feature title="Before and after, side by side" text="Every test runs twice, so you see what the patch changed and what it left alone.">
          <div className="lp-flip">
            {[1, 1, 1, 0, 0, 0, 1, 1].map((ok, i) => <i key={i} className={ok ? "" : "was-bad"} style={at(0.8 + i * 0.12)} />)}
            <p>Sample run: 5 of 8 passed before, 8 of 8 after.</p>
          </div>
        </Feature>
      </div>
    </section>
  );
}
