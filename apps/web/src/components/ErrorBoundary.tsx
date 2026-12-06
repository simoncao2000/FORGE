import { Component, type ErrorInfo, type ReactNode } from "react";

interface State {
  failed: boolean;
}

/** Last-resort boundary: plain markup only, so it still renders if the design system is what broke. */
export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { failed: false };

  static getDerivedStateFromError(): State {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("FORGE UI crashed", error, info.componentStack);
  }

  render(): ReactNode {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" style={{ padding: "2rem", maxWidth: "40rem", margin: "0 auto" }}>
        <h1>Something went wrong.</h1>
        <p>FORGE could not draw this page. Your data is unchanged. Reload the page to try again.</p>
        <p>
          <button type="button" onClick={() => { window.location.hash = "#/overview"; window.location.reload(); }}>
            Reload
          </button>
        </p>
      </div>
    );
  }
}
