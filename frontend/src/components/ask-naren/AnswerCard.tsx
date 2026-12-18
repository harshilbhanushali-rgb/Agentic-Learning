import type { AskNarenAnswer, AskNarenDocRef, AskNarenOlderCall } from '@/types';

import { scenarioLabel, speakerOf } from '@/lib/thread';

import { answerBlocks } from './answerBlocks';
import { boldSpans } from './boldSpans';

function Inline({ text }: { text: string }) {
  return (
    <>
      {boldSpans(text).map((span, i) =>
        span.bold ? <strong key={i} className="font-semibold">{span.text}</strong> : span.text,
      )}
    </>
  );
}

/** A docs url as a link target only when it is plainly http(s): the url comes from a service
 *  response, and an href must never be able to carry a script. */
function safeHref(url: string | undefined): string | undefined {
  return url && /^https?:\/\//i.test(url) ? url : undefined;
}

function DocLink({ doc }: { doc: { label: string; url?: string } }) {
  const href = safeHref(doc.url);
  return href ? (
    <a href={href} target="_blank" rel="noopener noreferrer"
       className="break-all font-medium text-primary underline underline-offset-2">
      {doc.label}
    </a>
  ) : (
    <span className="break-all font-medium text-ink">{doc.label}</span>
  );
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
  'September', 'October', 'November', 'December'];

/** The card's note when an answer used older AI-product calls: the oldest dated one by month,
 *  or plainly "an older call" when none carries a date. The service decides which calls count. */
export function olderCallNote(calls: AskNarenOlderCall[] | undefined): string | null {
  if (!calls || calls.length === 0) return null;
  const dated = calls.map((c) => c.date).filter((d): d is string => !!d && /^\d{4}-\d{2}/.test(d)).sort();
  const when = dated.length
    ? `a call from ${MONTHS[Number(dated[0].slice(5, 7)) - 1]} ${dated[0].slice(0, 4)}`
    : 'an older call';
  return `Uses ${when}. Product details may have changed since, so check before sharing.`;
}

/** Where a docs-quoted answer comes from (ADR 0020), said plainly: documentation, never an
 *  expert's words, and release notes named as such. */
function docsCaption(result: AskNarenAnswer): string {
  const where = result.citation.release_notes ? "From Joveo's release notes" : "From Joveo's product docs";
  return result.basis === 'docs' ? `${where} — no expert call covers this` : where;
}

/** The answer as headings, lists and paragraphs (`answerBlocks`), all rendered as escaped text. */
function AnswerBody({ text }: { text: string }) {
  return (
    <div className="flex max-w-[68ch] flex-col gap-3 text-[16px] leading-[1.7] text-ink">
      {answerBlocks(text).map((block, i) => {
        switch (block.kind) {
          case 'heading':
            return (
              <h3 key={i} className="mt-2 text-[16px] font-semibold text-ink first:mt-0">
                <Inline text={block.text} />
              </h3>
            );
          case 'bullets':
            return (
              <ul key={i} className="flex list-disc flex-col gap-1.5 pl-5 marker:text-ink-placeholder">
                {block.items.map((item, j) => <li key={j}><Inline text={item} /></li>)}
              </ul>
            );
          case 'numbered':
            return (
              <ol key={i} className="flex list-decimal flex-col gap-1.5 pl-5 marker:text-ink-placeholder">
                {block.items.map((item, j) => <li key={j}><Inline text={item} /></li>)}
              </ol>
            );
          case 'rule':
            return <hr key={i} className="border-line-subtle" />;
          default:
            return (
              <p key={i} className="whitespace-pre-line">
                <Inline text={block.text} />
              </p>
            );
        }
      })}
    </div>
  );
}

/**
 * An answered response: the guidance, then the verbatim line of Naren's it rests on, then
 * the situation it is about and the call it came from.
 *
 * The quote is shown, not hidden behind a disclosure. The service verified it verbatim
 * against the cited call before sending (the grounding gate), and that verification is the
 * reason to trust the answer -- putting the evidence one click away would leave a CSM
 * reading an assertion. Same reasoning as ADR 0002 on unredacted citations.
 *
 * THE SCENARIO IS NAMED (issue #16). In a thread a scenario identifier is inherited from
 * one message to the next, so a CSM who moves to a different client without saying so can
 * be given answers that are grounded, coherent and about the wrong situation. Nothing
 * server-side can catch that -- the answer looks correct from the inside. Naming the
 * scenario is what puts it in front of the one person who knows.
 *
 * A CONTRAST (issue #21) IS THE SAME CARD WITH THE CSM'S OWN REPLY SHOWN FIRST. It is an
 * `answered` response with the same guarantee -- a model wrote it and the gate verified a
 * quote -- so it is not a different outcome and not a different component. What differs is
 * that the answer is a comparison, and a comparison needs both sides on the page.
 *
 * NOTHING HERE SAYS THE CSM WAS RIGHT OR WRONG, and the absence is the design. Judging a
 * reply against a standard needs Layer D's grader; what this has is one real moment where
 * Naren faced the same thing. So the CSM's reply is presented as a neutral quotation with
 * no tick, no cross and no score -- a verdict rendered here would be believed on the
 * strength of one retrieved exchange.
 */
export function AnswerCard({ result }: { result: AskNarenAnswer }) {
  const fromDocs = result.citation.kind === 'docs';
  // Docs pages beyond the one quoted (or, on a call-quoted answer, every docs page used).
  const otherDocs: AskNarenDocRef[] = (result.docs_used ?? []).filter(
    (d) => !fromDocs || d.url !== result.citation.url,
  );
  return (
    // CHAT LAYOUT (2026-11-10, Vignesh: "close to Claude"): the answer is plain text, not a
    // card. The quote stays on the page, in its own box, for the reason above.
    <article className="flex flex-col gap-4">
      {result.my_reply && (
        <div className="flex flex-col gap-1">
          <span className="text-[13px] font-semibold text-ink-2">What you replied</span>
          <p className="text-[14px] leading-relaxed text-ink-2">{result.my_reply}</p>
        </div>
      )}

      <AnswerBody text={result.answer} />

      <figure className="flex flex-col gap-2 rounded-[14px] border border-line bg-surface px-[18px] py-3.5">
        <figcaption className="text-[13px] font-semibold text-primary">
          {fromDocs
            ? docsCaption(result)
            : `What ${result.citation.expert ?? speakerOf(result.citation.scenario_key)} said on the call`}
        </figcaption>
        <blockquote className="text-[14.5px] leading-relaxed text-ink">
          &ldquo;{result.quote}&rdquo;
        </blockquote>
        <dl className="flex flex-col gap-1 text-[12.5px] leading-relaxed text-ink-2">
          {fromDocs ? (
            <div className="flex flex-wrap gap-x-1.5">
              <dt>Page:</dt>
              <dd><DocLink doc={result.citation} /></dd>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap gap-x-1.5">
                <dt>Topic:</dt>
                <dd className="font-medium text-ink">{scenarioLabel(result.citation.scenario_key)}</dd>
              </div>
              <div className="flex flex-wrap gap-x-1.5">
                <dt>Call:</dt>
                {/* Raw filename for now. Issue #4 resolves `label` to an account and a date; this
                    renders whatever the service put in `label`, so that lands with no change here. */}
                <dd className="break-all font-medium text-ink">{result.citation.label}</dd>
              </div>
            </>
          )}
          {otherDocs.length > 0 && (
            <div className="flex flex-wrap gap-x-1.5">
              <dt>{fromDocs ? 'Also from the product docs:' : 'From the product docs:'}</dt>
              <dd className="flex flex-wrap gap-x-1.5">
                {otherDocs.map((doc, i) => (
                  <span key={doc.url}>{i > 0 && '· '}<DocLink doc={doc} /></span>
                ))}
              </dd>
            </div>
          )}
          {result.drawn_from && result.drawn_from.length > 1 && (
            <div className="flex flex-wrap gap-x-1.5">
              <dt>Drawn from {result.drawn_from.length} calls:</dt>
              <dd className="font-medium text-ink">
                {result.drawn_from.map((call) => call.label).join(' · ')}
              </dd>
            </div>
          )}
        </dl>
      </figure>

      {olderCallNote(result.older_calls) && (
        <p role="note" className="text-[12.5px] leading-relaxed text-ink-2">
          {olderCallNote(result.older_calls)}
        </p>
      )}
    </article>
  );
}
