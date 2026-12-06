import { useCallback, useEffect, useRef, useState } from "react";
import { forgeApi } from "../api/client";
import { EvidenceTag } from "../components/Evidence";
import { EmptyLedger, ErrorNotice, Loading, PageHeader } from "../components/Layout";
import { EventGlyph } from "../components/NavIcons";
import { errorMessage } from "../hooks/useAsync";
import type { ActivityItem } from "../types";
import { humanizeSummary, formatClockTime, formatDayHeading, localDayKey } from "../utils/format";
import { EMPTY_PROMPT } from "./Overview";

const PAGE = 40;
const POLL_MS = 5000;

export function groupByDay(items: readonly ActivityItem[]): Array<{ day: string; heading: string; items: ActivityItem[] }> {
  const groups: Array<{ day: string; heading: string; items: ActivityItem[] }> = [];
  for (const item of items) {
    const day = localDayKey(item.timestamp);
    const last = groups[groups.length - 1];
    if (last && last.day === day) last.items.push(item);
    else groups.push({ day, heading: formatDayHeading(item.timestamp), items: [item] });
  }
  return groups;
}

export function Activity() {
  const [items, setItems] = useState<ActivityItem[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const newestSeq = useRef(0);

  const loadFirst = useCallback(async () => {
    try {
      const res = await forgeApi.getActivity({ limit: PAGE });
      setItems(res.items);
      setHasMore(res.has_more);
      setNextBefore(res.next_before);
      newestSeq.current = Math.max(0, ...res.items.map((i) => i.sequence));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void loadFirst();
  }, [loadFirst]);

  // Poll for new rows only while the tab is visible.
  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState !== "visible" || newestSeq.current === 0) return;
      forgeApi
        .getActivity({ since: newestSeq.current, limit: PAGE })
        .then((res) => {
          if (res.items.length === 0) return;
          newestSeq.current = Math.max(newestSeq.current, ...res.items.map((i) => i.sequence));
          setFresh(new Set(res.items.map((i) => i.event_id)));
          setItems((prev) => {
            const known = new Set((prev ?? []).map((i) => i.event_id));
            const added = res.items.filter((i) => !known.has(i.event_id));
            return [...added.sort((a, b) => b.sequence - a.sequence), ...(prev ?? [])];
          });
        })
        .catch(() => undefined);
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, []);

  const loadMore = async () => {
    if (nextBefore === null) return;
    try {
      const res = await forgeApi.getActivity({ limit: PAGE, before: nextBefore });
      setItems((prev) => [...(prev ?? []), ...res.items]);
      setHasMore(res.has_more);
      setNextBefore(res.next_before);
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  if (error && !items) return <><PageHeader title="Activity" /><ErrorNotice message={error} onRetry={() => void loadFirst()} /></>;
  if (!items) return <><PageHeader title="Activity" /><Loading /></>;
  if (items.length === 0) {
    return (
      <>
        <PageHeader title="Activity" />
        <EmptyLedger
          title="No activity yet."
          description="Everything your agent does through FORGE, and everything you do with it, is logged here in order."
          prompt={EMPTY_PROMPT}
        />
      </>
    );
  }

  return (
    <>
      <PageHeader title="Activity" lead="Everything the agent and you did, newest first. Updates while this tab is open." />
      {groupByDay(items).map((group) => (
        <section className="day-group" key={group.day} aria-label={group.heading}>
          <h2 className="day-group__heading">{group.heading}</h2>
          <ul className="ledger-list">
            {group.items.map((item) => (
              <li className={`ledger-row${fresh.has(item.event_id) ? " ledger-row--new" : ""}`} key={item.event_id}>
                <div className="ledger-row__main">
                  <span className="activity-glyph"><EventGlyph type={item.type} /></span>
                  <div className="ledger-row__body">
                    <div>{humanizeSummary(item.summary)}</div>
                    {item.skill || item.agent_client ? (
                      <div className="ledger-row__sub mono">
                        {[item.skill, item.agent_client].filter(Boolean).join(" · ")}
                      </div>
                    ) : null}
                  </div>
                </div>
                <span className="ledger-row__aside">
                  {item.evidence_source ? <EvidenceTag kind={item.evidence_source} /> : null}
                  <span className="activity-time">{formatClockTime(item.timestamp)}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {hasMore ? (
        <p>
          <button className="row-link" onClick={() => void loadMore()}>Load older activity</button>
        </p>
      ) : null}
    </>
  );
}
