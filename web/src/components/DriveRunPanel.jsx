const counters = [
  ['Captured', 'captured'],
  ['Processed', 'processed'],
  ['Enqueued', 'enqueued'],
  ['Held without fix', 'held_no_fix'],
  ['Privacy failures', 'privacy_failed'],
  ['Detector failures', 'detector_failed'],
  ['Dropped', 'dropped_queue'],
  ['Queue depth', 'queue_depth'],
];

const states = {
  inactive: 'Stopped',
  failed: 'Failed',
  activating: 'Starting',
  active: 'Running',
  deactivating: 'Stopping',
  reloading: 'Restarting',
};

function elapsed(seconds) {
  if (seconds == null) return '—';
  return [
    Math.floor(seconds / 3600),
    Math.floor(seconds / 60) % 60,
    seconds % 60,
  ].map(part => String(part).padStart(2, '0')).join(':');
}

function localTime(value) {
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? new Date(timestamp).toLocaleString() : '—';
}

function Value({ label, value }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-[color:var(--muted)]">{label}</dt>
      <dd className="break-words text-sm font-bold tabular-nums">{value ?? '—'}</dd>
    </div>
  );
}

export default function DriveRunPanel({ status, statusError, ready, command, commandError, onChangeRun }) {
  const unit = status?.unit;
  const run = status?.run.data;
  const sync = status?.sync.data;
  const state = unit?.active_state;
  const controlsReady = ready && unit?.installed && !command;
  const uploadFailed = sync?.failed_permanent > 0 || Boolean(sync?.last_error);
  const lastAccepted = Date.parse(sync?.last_accepted_at);
  const runStarted = Date.parse(status?.started_at);
  const uploadsAccepted = !uploadFailed && state === 'active' &&
    lastAccepted >= runStarted && lastAccepted <= Date.now();
  const gps = run?.gps;

  return (
    <section className="card min-w-0 p-4" aria-labelledby="drive-run-heading">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="drive-run-heading" className="text-base font-extrabold">Drive run</h2>
          <p role="status" className="text-sm text-[color:var(--muted)]">
            {command === 'start' ? 'Starting…' : command === 'stop' ? 'Stopping…' :
              unit?.error || (ready && !unit?.installed ? 'Drive service unavailable' :
                states[state] || state || 'Checking service…')}
            {' · '}{elapsed(status?.elapsed_seconds)}
          </p>
        </div>
        <div className="grid w-full grid-cols-2 gap-2 sm:w-auto">
          <button type="button" disabled={!controlsReady || !['inactive', 'failed'].includes(state)}
            onClick={() => onChangeRun('start')}
            className="min-h-12 rounded-lg bg-[color:var(--ink)] px-5 font-bold text-white disabled:opacity-40">
            Start
          </button>
          <button type="button" disabled={!controlsReady || !['active', 'activating', 'reloading'].includes(state)}
            onClick={() => onChangeRun('stop')}
            className="min-h-12 rounded-lg border border-red-300 bg-red-50 px-5 font-bold text-red-800 disabled:opacity-40">
            Stop
          </button>
        </div>
      </div>

      {(commandError || statusError || run?.error) && (
        <p role="alert" className="mb-3 break-words text-sm font-semibold text-red-800">
          {[commandError, statusError, run?.error].filter(Boolean).join(' · ')}
        </p>
      )}
      {status?.run.freshness && status.run.freshness !== 'fresh' && (
        <p className="mb-2 text-xs text-[color:var(--muted)]">Run status · {status.run.freshness}</p>
      )}
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4 lg:grid-cols-8">
        {counters.map(([label, key]) => <Value key={key} label={label} value={run?.[key]} />)}
      </dl>
      <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 border-t border-[color:var(--line)] pt-3 sm:grid-cols-5">
        <Value label="GPS mode" value={gps?.mode} />
        <Value label="GPS freshness" value={gps?.fresh == null ? null : gps.fresh ? 'Fresh' : 'Stale'} />
        <Value label="GPS fix age" value={gps?.fix_age_s == null ? null : `${gps.fix_age_s}s`} />
        <Value label="SoC temperature" value={run?.soc_temp_c == null ? null : `${run.soc_temp_c} °C`} />
        <Value label="Throttle flags" value={run?.throttled} />
      </dl>
      <div className={`mt-4 rounded-lg border p-3 ${uploadFailed ? 'border-red-300 bg-red-50 text-red-800' :
        uploadsAccepted ? 'border-green-300 bg-green-50 text-green-800' : 'border-[color:var(--line)]'}`}>
        <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
          <h3 className="text-sm font-bold">{uploadsAccepted ? 'Uploads accepted' : uploadFailed ? 'Upload error' : 'Upload outbox'}</h3>
          {status?.sync.freshness && status.sync.freshness !== 'fresh' && (
            <span className="text-xs">Sync status · {status.sync.freshness}</span>
          )}
        </div>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4">
          <Value label="Pending" value={sync?.pending} />
          <Value label="Sent" value={sync?.sent} />
          <Value label="Permanently failed" value={sync?.failed_permanent} />
          <Value label="Last accepted upload" value={localTime(sync?.last_accepted_at)} />
        </dl>
        {sync?.last_error && <p className="mt-2 break-words text-sm font-semibold">{sync.last_error}</p>}
      </div>
    </section>
  );
}
