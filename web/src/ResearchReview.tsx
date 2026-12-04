import { useCallback, useState, type FormEvent } from 'react';
import { ApiError, commandId, type FactoryReview, type LabApi, type MutationReview } from './api';
import { useResource } from './resources';
import { FieldList, Panel, ResourceNotice, Status, title } from './ui';

type ReviewKind = 'factory' | 'mutation';

export function ResearchReview({ kind, id, runId, api, onChange, openSettings }: {
  kind: ReviewKind; id: string; runId?: string; api: LabApi; onChange: () => void; openSettings: () => void;
}) {
  const [recorded, setRecorded] = useState<FactoryReview | MutationReview | null>(null);
  const [decision, setDecision] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [reason, setReason] = useState('');
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const load = useCallback((signal: AbortSignal) => kind === 'factory' ? api.factoryReview(id, signal) :
    api.mutationReview(runId!, id, signal), [api, id, kind, runId, refresh]);
  const result = useResource<FactoryReview | MutationReview>(load);
  const detail = recorded ?? result.data;
  const draft = detail && 'report_sha256' in detail ? detail : null;
  const mutation = detail && 'outcome' in detail ? detail : null;
  const canApprove = draft?.editable ?? mutation?.can_approve ?? false;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!detail?.editable || !decision || !confirmed || waiting) return;
    const approve = decision === 'approve';
    if (approve && !canApprove) return;
    if (mutation && !reason.trim()) return;
    if ((draft && !draft.report_sha256) || (mutation && !runId)) return;
    setWaiting(true);
    setError('');
    try {
      const changed = draft ? await api.decideFactory(id, {
        approved: approve, expected_revision: detail.revision, report_sha256: draft.report_sha256!,
        command_id: commandId(),
      }) : await api.decideMutation(runId!, id, {
        approve, expected_revision: detail.revision, reason: reason.trim(),
      });
      if (changed.id !== detail.id || changed.revision <= detail.revision || changed.editable) {
        throw new Error('Review acknowledgement was not verified.');
      }
      setRecorded(changed);
      onChange();
    } catch (problem) {
      const conflict = problem instanceof ApiError && problem.status === 409;
      setError(conflict ? 'The review changed. Check the latest evidence and choose a new decision.' :
        'The decision could not be verified. Check the latest review state.');
      setRefresh((value) => value + 1);
      setConfirmed(false);
    } finally { setWaiting(false); }
  }

  return <Panel title={kind === 'factory' ? 'Benchmark review' : 'Mutation review'}
    subtitle={draft?.family ?? id} actions={detail && <Status value={detail.state} />}>
    {detail ? <>
      {draft && <FieldList entries={[
        ['Reference', draft.reference_passed == null ? 'Awaiting validation' : draft.reference_passed ? 'Passed' : 'Failed'],
        ['Verifier review', draft.verifier_reviewed ? 'Complete' : 'Pending'],
        ['Negative cases rejected', draft.negatives_rejected == null ? 'Unknown' : `${draft.negatives_rejected} of ${draft.negative_cases}`],
        ['Evidence', draft.report_sha256 ? <code className="digest">{draft.report_sha256}</code> : 'Awaiting report'],
      ]} />}
      {mutation && <FieldList entries={[
        ['Evidence outcome', title(mutation.outcome.replaceAll('_', ' '))],
        ['Parent', <code className="digest">{mutation.parent_sha256}</code>],
        ['Candidate', <code className="digest">{mutation.child_sha256}</code>],
      ]} />}
      {detail.editable && <form className="settings-form" onSubmit={submit}>
        <label className="input-label">Review decision
          <select value={decision} onChange={(event) => { setDecision(event.target.value); setConfirmed(false); }}>
            <option value="">Choose a decision</option>
            {canApprove && <option value="approve">Approve</option>}
            <option value="decline">Decline</option>
          </select>
        </label>
        {mutation && <label className="input-label">Reason<textarea value={reason} maxLength={512} required
          onChange={(event) => setReason(event.target.value)} /></label>}
        <label className="row"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
          Confirm review decision</label>
        <button className="primary" disabled={!decision || !confirmed || waiting}>
          {waiting ? 'Recording' : 'Record decision'}
        </button>
      </form>}
      {recorded && <p className="notice success" role="status">Decision recorded at revision {recorded.revision}.</p>}
      {error && <p className="notice warning" role="alert">{error}</p>}
    </> : <ResourceNotice resource={result} empty="Review unavailable" openSettings={openSettings} />}
  </Panel>;
}
