"use client";

import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";
import { fmtDate, type Notify, type PubYouTubeStatus } from "@/lib/publishing-types";
import { cn } from "@/lib/utils";
import { Disclaimer } from "./bits";
import { Link2, Unlink, Youtube } from "lucide-react";

export function PublishingYouTube({ yt, reload, notify }: { yt: PubYouTubeStatus | null; reload: () => void; notify: Notify }) {
  const [busy, setBusy] = useState(false);

  async function connect() {
    setBusy(true);
    try {
      // Google's official consent screen; we return here with ?youtube=connected
      const { authorization_url } = await api.get<{ authorization_url: string }>("/publishing/youtube/start");
      window.location.href = authorization_url;
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not start the YouTube connection", "error");
      setBusy(false);
    }
  }

  async function disconnect(id: string, title: string) {
    if (!window.confirm(`Disconnect “${title}”? Its scheduled posts will be cancelled.`)) return;
    try {
      const r = await api.delete<{ cancelled_posts: number }>(`/publishing/youtube/channels/${id}`);
      notify(`Disconnected.${r.cancelled_posts ? ` ${r.cancelled_posts} scheduled post(s) cancelled.` : ""}`);
      reload();
    } catch (err) { notify(err instanceof Error ? err.message : "Disconnect failed", "error"); }
  }

  if (!yt) return <p className="text-xs text-muted-foreground">Loading…</p>;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2 pb-2">
          <CardTitle className="flex items-center gap-2 text-sm"><Youtube className="h-4 w-4 text-red-600" /> Connected YouTube channels</CardTitle>
          <Button size="sm" className="bg-red-600 hover:bg-red-700" onClick={connect} disabled={busy || !yt.configured}>
            <Link2 className="mr-1 h-4 w-4" /> {yt.channels.length ? "Connect another channel" : "Connect YouTube"}
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {!yt.configured ? (
            <Disclaimer>
              The server has no Google OAuth client yet. Set <code>{yt.missing.join(", ")}</code> in <code>backend/.env</code> and add
              <code> {yt.redirect_uri}</code> as an authorized redirect URI in Google Cloud Console (see the setup guide).
            </Disclaimer>
          ) : null}

          {yt.channels.length === 0 ? (
            <p className="text-xs text-muted-foreground">No channel connected. You will be sent to Google to approve upload access; you can revoke it at any time.</p>
          ) : (
            <div className="divide-y">
              {yt.channels.map((c) => (
                <div key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                  <div className="flex min-w-0 items-center gap-3">
                    {c.thumbnail_url ? (
                       
                      <img src={c.thumbnail_url} alt="" className="h-9 w-9 rounded-full border object-cover" referrerPolicy="no-referrer" />
                    ) : <div className="flex h-9 w-9 items-center justify-center rounded-full bg-red-100"><Youtube className="h-4 w-4 text-red-600" /></div>}
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">{c.title || c.channel_id}</p>
                      <p className="text-xs text-muted-foreground">Connected {fmtDate(c.connected_at)}</p>
                    </div>
                    <Badge className={cn("text-[11px]", c.status === "connected" ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800")}>
                      {c.status === "connected" ? "Connected" : "Reconnect needed"}
                    </Badge>
                  </div>
                  <div className="flex gap-1">
                    {c.status !== "connected" ? <Button size="sm" variant="outline" onClick={connect} disabled={busy}>Reconnect</Button> : null}
                    <Button size="sm" variant="outline" className="text-red-700" onClick={() => disconnect(c.id, c.title || c.channel_id)}>
                      <Unlink className="mr-1 h-3 w-3" /> Disconnect
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2"><CardTitle className="text-sm">What access is requested</CardTitle></CardHeader>
        <CardContent className="space-y-1 text-xs text-muted-foreground">
          <p>· <b>Upload videos</b> to your channel (YouTube Data API v3, <code>youtube.upload</code>).</p>
          <p>· <b>View your channel name</b> to show which channel is connected (<code>youtube.readonly</code>).</p>
          <p>· Tokens are stored encrypted on the server and never sent to the browser. Disconnecting revokes them at Google.</p>
        </CardContent>
      </Card>
    </div>
  );
}
