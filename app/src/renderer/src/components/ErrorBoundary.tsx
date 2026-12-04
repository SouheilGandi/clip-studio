import { Component, ReactNode } from 'react'
import { AlertTriangle, Copy, RotateCcw } from 'lucide-react'
import { Button } from '@/components/ui/button'

/** Keeps one broken screen from blanking the whole window, and reports what broke. */
export class ErrorBoundary extends Component<{ children: ReactNode; onError: (msg: string, detail: string) => void; resetKey?: unknown },
  { error: Error | null; stack: string }> {
  state = { error: null as Error | null, stack: '' }

  static getDerivedStateFromError(error: Error) { return { error } }

  componentDidCatch(error: Error, info: { componentStack?: string | null }) {
    const stack = `${error.stack ?? error.message}\n\nScreen:${info.componentStack ?? ''}`
    this.setState({ stack })
    this.props.onError(`Screen crashed: ${error.message}`, stack)
  }

  componentDidUpdate(prev: { resetKey?: unknown }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null, stack: '' })
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="mx-auto mt-10 max-w-xl rounded-3xl bg-panel p-8 text-center">
        <AlertTriangle size={28} className="mx-auto text-bad" />
        <h2 className="mt-3 text-xl font-bold">This screen hit an error</h2>
        <p className="mt-2 text-sm text-muted">It is saved in Problems. Your clips and settings are safe.</p>
        <p className="mt-3 break-words font-mono text-xs text-dim">{this.state.error.message}</p>
        <div className="mt-5 flex justify-center gap-2">
          <Button variant="primary" onClick={() => this.setState({ error: null, stack: '' })}><RotateCcw size={15} /> Try again</Button>
          <Button onClick={() => navigator.clipboard.writeText(`${this.state.error?.message}\n\n${this.state.stack}`)}><Copy size={15} /> Copy details</Button>
        </div>
      </div>
    )
  }
}
