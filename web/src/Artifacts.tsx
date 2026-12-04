import { useCallback, useEffect, useState } from 'react';
import { Download, Eye } from 'lucide-react';
import { type Artifact, type LabApi } from './api';
import { useResource } from './resources';
import { count, Empty, FieldList, Panel, ResourceNotice, title } from './ui';

function ImagePreview({ source, name }: { source: Blob; name: string }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const value = URL.createObjectURL(source);
    setUrl(value);
    return () => URL.revokeObjectURL(value);
  }, [source]);
  return url ? <img className="artifact-image" src={url} alt={name} /> : null;
}

function ArtifactPreview({ api, runId, artifact, openSettings }: {
  api: LabApi; runId: string; artifact: Artifact; openSettings: () => void;
}) {
  const load = useCallback(async (signal: AbortSignal) => {
    const blob = await api.artifact(runId, artifact.id, true, signal);
    return artifact.kind === 'png' ? blob : blob.text();
  }, [api, runId, artifact.id, artifact.kind]);
  const preview = useResource(load);
  return <Panel title={artifact.name} subtitle="Artifact preview">
    <FieldList entries={[
      ['Bytes', count(artifact.size)],
      ['SHA-256', <code className="digest">{artifact.sha256}</code>],
    ]} />
    {typeof preview.data === 'string' ? <pre className="event-payload" tabIndex={0}>{preview.data}</pre> :
      preview.data ? <ImagePreview source={preview.data} name={artifact.name} /> :
        <ResourceNotice resource={preview} empty="Preview unavailable" openSettings={openSettings} />}
  </Panel>;
}

export function ArtifactsPanel({ api, runId, refresh, openSettings }: {
  api: LabApi; runId?: string; refresh: number; openSettings: () => void;
}) {
  const [cursors, setCursors] = useState([0]);
  const [selected, setSelected] = useState<Artifact | null>(null);
  const [downloading, setDownloading] = useState<number | null>(null);
  const [error, setError] = useState(false);
  const after = cursors[cursors.length - 1];
  const load = useCallback((signal: AbortSignal) => api.artifacts(runId!, after, signal), [api, runId, after, refresh]);
  const records = useResource(runId ? load : null);

  async function download(artifact: Artifact) {
    if (!runId || downloading !== null) return;
    setError(false);
    setDownloading(artifact.id);
    try {
      const source = await api.artifact(runId, artifact.id);
      const address = URL.createObjectURL(source);
      const anchor = document.createElement('a');
      anchor.href = address;
      anchor.download = artifact.name;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(address), 1000);
    } catch { setError(true); }
    finally { setDownloading(null); }
  }

  const next = typeof records.data?.next_cursor === 'number' ? records.data.next_cursor : null;
  return <>
    <Panel title="Run artifacts">
      {records.data?.items.length ? <div className="table-scroll"><table>
        <thead><tr><th>File</th><th>Format</th><th>Bytes</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{records.data.items.map((artifact) => <tr key={artifact.id}>
          <td><strong>{artifact.name}</strong>{artifact.snapshot_sha256 &&
            <><br /><code className="muted">{artifact.snapshot_sha256}</code></>}</td>
          <td>{title(artifact.kind)}</td><td className="numbers">{count(artifact.size)}</td>
          <td className="end"><div className="row">
            {artifact.kind !== 'snapshot' && <button className="icon-button" aria-label={`Preview ${artifact.name}`}
              onClick={() => setSelected(artifact)}><Eye size={16} /></button>}
            <button className="icon-button" aria-label={`Download ${artifact.name}`} disabled={downloading !== null}
              onClick={() => void download(artifact)}><Download size={16} /></button>
          </div></td>
        </tr>)}</tbody>
      </table></div> : runId ?
        <ResourceNotice resource={records} empty="No artifacts recorded" openSettings={openSettings} /> :
        <Empty title="No run selected" text="Choose a saved run to inspect its artifacts." />}
      {(after > 0 || next != null) && <div className="panel-controls row">
        <button className="subtle" disabled={after === 0} onClick={() => setCursors(cursors.slice(0, -1))}>Previous</button>
        <button className="subtle" disabled={next == null} onClick={() => next != null && setCursors([...cursors, next])}>Next</button>
      </div>}
      {error && <p className="notice warning" role="alert">Could not download the artifact.</p>}
    </Panel>
    {selected && runId && <ArtifactPreview key={selected.id} api={api} runId={runId}
      artifact={selected} openSettings={openSettings} />}
  </>;
}
