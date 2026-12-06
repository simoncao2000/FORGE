import { useCallback, useEffect, useRef, useState } from "react";
import { forgeApi } from "../api/client";
import { EvidenceTag } from "../components/Evidence";
import { EmptyLedger, ErrorNotice, Loading, PageHeader } from "../components/Layout";
import { EventGlyph } from "../components/NavIcons";
import { errorMessage } from "../hooks/useAsync";
import type { ActivityItem } from "../types";
import { appendUnique, prependUnique } from "../utils/activity";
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
  const [moreError, setMoreError] = useState<string | null>(null);
  const newestSeq = useRef(0);
  const loadingMore = useRef(false);
  // Bumped by every reload and on unmount; a load-more response from an older epoch is dropped.
  const epoch = useRef(0);

  useEffect(() => () => { epoch.current += 1; }, []);

  const loadFirst = useCallback(async () => {
    const mine = ++epoch.current;
    loadingMore.current = false;
    try {
      const res = await forgeApi.getActivity({ limit: PAGE });
      if (mine !== epoch.current) return;
      setItems(res.items);
      setHasMore(res.has_more);
      setNextBefore(res.next_before);
      newestSeq.current = Math.max(0, ...res.items.map((i) => i.sequence));
      setError(null);
      setMoreError(null);
    } catch (e) {
      if (mine === epoch.current) setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void loadFirst();
    // Invalidate in-flight loads and polls on unmount.
    return () => {
      epoch.current++;
    };
  }, [loadFirst]);

  // Poll for new rows only while the tab is visible.
  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      const mine = epoch.current;
      forgeApi
        .getActivity({ since: newestSeq.current, limit: PAGE })
        .then((res) => {
          if (mine !== epoch.current) return;
          // More rows than one page arrived: the gap is unknown, so start over.
          if (res.has_more) return void loadFirst();
          if (res.items.length === 0) return;
          newestSeq.current = Math.max(newestSeq.current, ...res.items.map((i) => i.sequence));
          setFresh(new Set(res.items.map((i) => i.event_id)));
          setItems((prev) => prependUnique(prev ?? [], res.items));
        })
        .catch(() => undefined);
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [loadFirst]);

  const loadMore = async () => {
    if (nextBefore === null || loadingMore.current) return;
    loadingMore.current = true;
    const mine = epoch.current;
    try {
      const res = await forgeApi.getActivity({ limit: PAGE, before: nextBefore });
      if (mine !== epoch.current) return;
      setItems((prev) => appendUnique(prev ?? [], res.items));
      setHasMore(res.has_more);
      setNextBefore(res.next_before);
      setMoreError(null);
    } catch (e) {
      if (mine === epoch.current) setMoreError(errorMessage(e));
    } finally {
      if (mine === epoch.current) loadingMore.current = false;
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
      {moreError ? <ErrorNotice message={moreError} onRetry={() => void loadMore()} /> : null}
    </>
  );
}
