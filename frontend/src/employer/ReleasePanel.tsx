import { FollowUpPanel } from './FollowUp';
import { PublicationPanel } from './Publication';

export function ReleasePanel({ versionId, preferredDemand, preferredConnection, onDirty }: {
  versionId: string; preferredDemand?: string; preferredConnection?: string; onDirty?: (dirty: boolean) => void;
}) {
  return <section className="document employer-release" aria-labelledby="resume-release-heading">
    <h2 id="resume-release-heading">Выпуск принятой версии</h2>
    <details><summary>Письма и отказы</summary>
      <FollowUpPanel versionId={versionId} preferredDemand={preferredDemand}
        preferredConnection={preferredConnection} onDirty={onDirty} />
    </details>
    <details><summary>Публикация на hh</summary><PublicationPanel versionId={versionId} /></details>
  </section>;
}
