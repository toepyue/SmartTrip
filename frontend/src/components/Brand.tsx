// The supplied square artwork includes generous white margins. Frame the original
// with CSS so that the wordmark and check stay exactly as drawn.
export default function Brand() {
  return <span className="wordmark">
    <img src="/smarttrip.png" width={2048} height={2048} alt="SmartTrip" />
  </span>
}
