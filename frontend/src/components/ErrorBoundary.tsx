import { Component, ReactNode } from "react";

/** Shows the error instead of a blank page if a screen crashes, so it can be reported. */
export default class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="error">
        <b>This page hit an error</b> — please send a screenshot of this box.
        <pre className="log" style={{ marginTop: 10 }}>{String(this.state.error?.stack ?? this.state.error)}</pre>
        <p className="small">Browser: {navigator.userAgent}</p>
        <button className="secondary" onClick={() => location.reload()}>Reload</button>
      </div>
    );
  }
}
