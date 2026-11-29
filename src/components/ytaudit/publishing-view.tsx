"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import type {
  Notify, PubData, PubOverview, PubPost, PubProject, PubVideo, PubYouTubeStatus,
} from "@/lib/publishing-types";
import { cn } from "@/lib/utils";
import { PublishingDashboard } from "./publishing-dashboard";
import { PublishingProjects } from "./publishing-projects";
import { PublishingVideos } from "./publishing-videos";
import { PublishingYouTube } from "./publishing-youtube";

const FLASH: Record<string, { text: string; ok: boolean }> = {
  connected: { text: "YouTube channel connected.", ok: true },
  denied: { text: "YouTube access was not granted, so nothing was connected.", ok: false },
  no_channel: { text: "That Google account has no YouTube channel. Create one on YouTube and try again.", ok: false },
  missing_scope: { text: "Upload permission was not granted. Connect again and tick the upload permission.", ok: false },
  error: { text: "Could not connect YouTube. Please try again.", ok: false },
};

const EMPTY: PubData = { overview: null, projects: [], videos: [], posts: [], yt: null };

/** Video Publishing: product images -> video (upload or auto-generate) -> R2 -> schedule -> YouTube. */
export function PublishingView({ flash }: { flash?: string | null }) {
  const [tab, setTab] = useState(flash ? "youtube" : "dashboard");
  const [data, setData] = useState<PubData>(EMPTY);
  const [loaded, setLoaded] = useState(false);
  const [notice, setNotice] = useState<{ text: string; ok: boolean } | null>(flash && FLASH[flash] ? FLASH[flash] : null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const notify: Notify = useCallback((text, kind = "ok") => {
    setNotice({ text, ok: kind === "ok" });
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setNotice(null), 7000);
  }, []);

  const reload = useCallback(async () => {
    try {
      const [overview, projects, videos, posts, yt] = await Promise.all([
        api.get<PubOverview>("/publishing/overview"),
        api.get<{ items: PubProject[] }>("/publishing/projects"),
        api.get<{ items: PubVideo[] }>("/publishing/videos"),
        api.get<{ items: PubPost[] }>("/publishing/posts"),
        api.get<PubYouTubeStatus>("/publishing/youtube/status"),
      ]);
      setData({ overview, projects: projects.items, videos: videos.items, posts: posts.items, yt });
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not load publishing data", "error");
    } finally {
      setLoaded(true);
    }
  }, [notify]);

  useEffect(() => { reload(); }, [reload]);

  // Keep the queue live: poll while something is in flight, slowly otherwise.
  const busy = data.posts.some((p) => p.status === "processing" || p.status === "scheduled")
    || data.videos.some((v) => v.status === "generating");
  useEffect(() => {
    const id = setInterval(reload, busy ? 10_000 : 30_000);
    return () => clearInterval(id);
  }, [reload, busy]);

  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const o = data.overview;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold">Video Publishing</h1>
        <p className="text-xs text-muted-foreground">
          Product images → promo video → cloud storage → schedule → automatic YouTube upload
          {o ? ` · storage: ${o.storage === "r2" ? "Cloudflare R2" : o.storage === "local" ? "server disk (dev)" : "not configured"}` : ""}
        </p>
      </div>

      {notice ? (
        <p role="status" className={cn("rounded-md border px-3 py-2 text-xs",
          notice.ok ? "border-emerald-200 bg-emerald-50 text-emerald-900" : "border-red-200 bg-red-50 text-red-900")}>
          {notice.text}
        </p>
      ) : null}

      {o && !o.publisher_enabled ? (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          The background publisher is switched off (<code>PUBLISHER_ENABLED=false</code>), so scheduled posts will not upload.
        </p>
      ) : null}

      {!loaded ? <p className="text-xs text-muted-foreground">Loading…</p> : (
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList className="flex-wrap">
            <TabsTrigger value="dashboard">Dashboard</TabsTrigger>
            <TabsTrigger value="projects">Projects &amp; images</TabsTrigger>
            <TabsTrigger value="videos">Videos</TabsTrigger>
            <TabsTrigger value="youtube">YouTube</TabsTrigger>
          </TabsList>
          <TabsContent value="dashboard" className="mt-4">
            <PublishingDashboard data={data} channels={data.yt?.channels ?? []} reload={reload} notify={notify} goTo={setTab} />
          </TabsContent>
          <TabsContent value="projects" className="mt-4">
            <PublishingProjects data={data} reload={reload} notify={notify} goTo={setTab} />
          </TabsContent>
          <TabsContent value="videos" className="mt-4">
            <PublishingVideos data={data} reload={reload} notify={notify} />
          </TabsContent>
          <TabsContent value="youtube" className="mt-4">
            <PublishingYouTube yt={data.yt} reload={reload} notify={notify} />
          </TabsContent>
        </Tabs>
      )}
    </div>
  );
}
