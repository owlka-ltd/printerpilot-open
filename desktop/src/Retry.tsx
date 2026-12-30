// C13 / C22 (review): a message that says "try again" has the button for it. One small button, used under every screen's
// "the hub did not answer" box, so a hiccup is one press from fixed instead of a wait for the next poll.
export function RetryButton({ onRetry, testId = 'retry' }: { onRetry: () => void; testId?: string }) {
  return (
    <div style={{ marginTop: 8 }}>
      <button className="secondary" onClick={onRetry} data-testid={testId}>
        Try again
      </button>
    </div>
  )
}
