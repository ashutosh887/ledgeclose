import { Component, type ErrorInfo, type ReactNode } from "react"

/** Keeps one broken screen or dialog from blanking the whole app; shows the error and a way back. */
export class ErrorBoundary extends Component<{ children: ReactNode; fallback?: (error: Error, reset: () => void) => ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  componentDidCatch(error: Error, info: ErrorInfo) {
    // a chunk from an older build: reload once to get the current one
    if (/dynamically imported module|Importing a module script failed/i.test(error.message) && !sessionStorage.getItem("ledgeclose-chunk-reload")) {
      sessionStorage.setItem("ledgeclose-chunk-reload", "1")
      window.location.reload()
      return
    }
    console.error("LedgeClose screen error", error, info.componentStack)
  }
  reset = () => this.setState({ error: null })
  render() {
    const { error } = this.state
    if (!error) return this.props.children
    if (this.props.fallback) return this.props.fallback(error, this.reset)
    return (
      <div role="alert" className="rounded-lg border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive">
        <p className="font-medium">This screen hit an error and stopped: {error.message}</p>
        <p className="mt-1 text-destructive/80">
          The rest of the app still works.{" "}
          <button type="button" className="underline underline-offset-2" onClick={this.reset}>Try again</button>{" "}
          or <a className="underline underline-offset-2" href="#/app">go to the day-one close</a>.
        </p>
      </div>
    )
  }
}
