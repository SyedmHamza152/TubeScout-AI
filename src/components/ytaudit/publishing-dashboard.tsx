"use client";

import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";
import {
  STATUS_LABEL, STATUS_STYLE, fmtDate,
  type Notify, type PostStatus, type PubChannel, type PubData, type PubPost,
} from "@/lib/publishing-types";
import { cn } from "@/lib/utils";
import { EmptyState, StatCard } from "./bits";
import { ScheduleDialog } from "./publishing-schedule-dialog";
import { ExternalLink, Pencil, Play, RotateCcw, Trash2 } from "lucide-react";

const FILTERS: Array<{ key: PostStatus | "all"; label: string }> = [
  { key: "all", label: "All" },
  { key: "scheduled", label: "Scheduled" },
  { key: "processing", label: "Uploading" },
  { key: "published", label: "Published" },
  { key: "failed", label: "Failed" },
];

export function PublishingDashboard({ data, channels, reload, notify, goTo }: {
  data: PubData;
  channels: PubChannel[];
  reload: () => void;
  notify: Notify;
  goTo: (tab: string) => void;
}) {
  const [filter, setFilter] = useState<PostStatus | "all">("all");
  const [editing, setEditing] = useState<PubPost | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const counts = data.overview?.counts;

  const posts = useMemo(() => {
    const rows = data.posts.filter((p) => filter === "all" || p.status === filter);
    // upcoming first (soonest), then everything else newest first
    const upcoming = rows.filter((p) => p.status === "scheduled" || p.status === "processing")
      .sort((a, b) => +new Date(a.scheduled_at) - +new Date(b.scheduled_at));
    const rest = rows.filter((p) => p.status !== "scheduled" && p.status !== "processing")
      .sort((a, b) => +new Date(b.scheduled_at) - +new Date(a.scheduled_at));
    return [...upcoming, ...rest];
  }, [data.posts, filter]);

  async function act(id: string, label: string, fn: () => Promise<unknown>, ok: string) {
    setBusy(`${id}:${label}`);
    try {
      await fn();
      notify(ok);
      reload();
    } catch (err) {
      notify(err instanceof Error ? err.message : `${label} failed`, "error");
    } finally {
      setBusy(null);
    }
  }

  const needsSetup = data.overview && (data.yt?.channels.length ?? 0) === 0;

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard title="Scheduled" value={counts?.scheduled ?? 0} sub="waiting for their publish time" />
        <StatCard title="Uploading now" value={counts?.processing ?? 0} sub="being sent to YouTube" />
        <StatCard title="Published" value={counts?.published ?? 0} sub="live on YouTube" />
        <StatCard title="Failed" value={counts?.failed ?? 0} sub={counts?.failed ? "see the reason below" : "nothing needs attention"} />
      </div>

      {needsSetup ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <span>Connect a YouTube channel to start publishing automatically.</span>
          <Button size="sm" variant="outline" onClick={() => goTo("youtube")}>Connect YouTube</Button>
        </div>
      ) : null}

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-2">
          <CardTitle className="text-sm">Publishing queue</CardTitle>
          <div className="flex flex-wrap gap-1">
            {FILTERS.map((f) => (
              <button key={f.key} onClick={() => setFilter(f.key)}
                className={cn("rounded-md px-2.5 py-1 text-xs",
                  filter === f.key ? "bg-indigo-600 text-white" : "border text-stone-600 hover:bg-stone-50")}>
                {f.label}
              </button>
            ))}
          </div>
        </CardHeader>
        <CardContent>
          {posts.length === 0 ? (
            <EmptyState title="Nothing here yet"
              hint="Upload or generate a video, then press “Schedule” on it. Scheduled, uploading, published and failed posts all show up in this list." />
          ) : (
            <div className="divide-y">
              {posts.map((p) => (
                <div key={p.id} className="flex flex-col gap-2 py-3 md:flex-row md:items-center md:justify-between">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="truncate text-sm font-medium">{p.title}</p>
                      <Badge className={cn("text-[11px]", STATUS_STYLE[p.status])}>{STATUS_LABEL[p.status]}</Badge>
                      <span className="text-[11px] capitalize text-muted-foreground">{p.privacy}</span>
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {p.channel_title || "No channel"} ·{" "}
                      {p.status === "published" ? `published ${fmtDate(p.published_at)}` : `${p.status === "failed" ? "was due" : "publishes"} ${fmtDate(p.scheduled_at)}`}
                      {p.status === "scheduled" && p.attempts > 0 ? ` · retry at ${fmtDate(p.run_at)}` : ""}
                    </p>
                    {p.status === "published" && p.youtube_url ? (
                      <a href={p.youtube_url} target="_blank" rel="noreferrer"
                        className="inline-flex items-center gap-1 text-xs text-indigo-700 hover:underline">
                        <ExternalLink className="h-3 w-3" /> {p.youtube_url}
                      </a>
                    ) : null}
                    {p.error ? <p className="text-xs text-red-700">{p.error}</p> : null}
                    {p.warning ? <p className="text-xs text-amber-700">{p.warning}</p> : null}
                  </div>

                  <div className="flex shrink-0 flex-wrap gap-1">
                    {p.status === "scheduled" ? (
                      <Button size="sm" variant="outline" disabled={busy !== null}
                        onClick={() => act(p.id, "publish", () => api.post(`/publishing/posts/${p.id}/publish-now`),
                          "Queued — it will upload within about a minute.")}>
                        <Play className="mr-1 h-3 w-3" /> Publish now
                      </Button>
                    ) : null}
                    {p.status === "failed" ? (
                      <Button size="sm" variant="outline" disabled={busy !== null}
                        onClick={() => act(p.id, "retry", () => api.post(`/publishing/posts/${p.id}/retry`), "Retry queued.")}>
                        <RotateCcw className="mr-1 h-3 w-3" /> Retry
                      </Button>
                    ) : null}
                    {p.status === "scheduled" || p.status === "failed" || p.status === "cancelled" ? (
                      <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => setEditing(p)}>
                        <Pencil className="mr-1 h-3 w-3" /> {p.status === "scheduled" ? "Edit" : "Reschedule"}
                      </Button>
                    ) : null}
                    {p.status !== "processing" ? (
                      <Button size="sm" variant="outline" className="text-red-700" disabled={busy !== null}
                        onClick={() => {
                          const msg = p.status === "published"
                            ? "Remove this record from the dashboard? The video stays on YouTube."
                            : "Delete this scheduled post?";
                          if (window.confirm(msg)) act(p.id, "delete", () => api.delete(`/publishing/posts/${p.id}`), "Removed.");
                        }}>
                        <Trash2 className="h-3 w-3" />
                      </Button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <ScheduleDialog open={editing !== null} onOpenChange={(o) => { if (!o) setEditing(null); }}
        channels={channels} post={editing} onDone={reload} notify={notify} />
    </div>
  );
}
