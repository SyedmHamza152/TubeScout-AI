"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import {
  CATEGORIES, localInputToIso, parseTags, toLocalInput,
  type Notify, type Privacy, type PubChannel, type PubPost, type PubVideo,
} from "@/lib/publishing-types";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  channels: PubChannel[];
  /** Schedule a new post for this video */
  video?: PubVideo | null;
  /** Edit / reschedule this post */
  post?: PubPost | null;
  onDone: () => void;
  notify: Notify;
}

export function ScheduleDialog({ open, onOpenChange, channels, video, post, onDone, notify }: Props) {
  const [channelId, setChannelId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState("");
  const [privacy, setPrivacy] = useState<Privacy>("public");
  const [category, setCategory] = useState("22");
  const [when, setWhen] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const usable = channels.filter((c) => c.status === "connected");
  const editing = Boolean(post);
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;

  useEffect(() => {
    if (!open) return;
    setError(null);
    if (post) {
      setChannelId(post.channel_id ?? "");
      setTitle(post.title);
      setDescription(post.description);
      setTags(post.tags.join(", "));
      setPrivacy(post.privacy);
      setCategory(post.category_id);
      setWhen(toLocalInput(post.status === "scheduled" ? post.scheduled_at : null));
    } else if (video) {
      setChannelId(usable[0]?.id ?? "");
      setTitle(video.title);
      setDescription(video.description);
      setTags(video.tags.join(", "));
      setPrivacy(video.privacy);
      setCategory(video.category_id);
      setWhen(toLocalInput(null));
    }
     
  }, [open, post, video]);

  async function submit() {
    setError(null);
    if (!channelId) return setError("Connect and select a YouTube channel first.");
    if (!title.trim()) return setError("Title is required.");
    if (!when) return setError("Choose a publishing date and time.");
    const at = new Date(when);
    if (Number.isNaN(at.getTime()) || at.getTime() < Date.now() + 30_000) {
      return setError("Choose a publishing time in the future.");
    }
    const body = {
      channel_id: channelId, title: title.trim(), description, tags: parseTags(tags),
      privacy, category_id: category, scheduled_at: localInputToIso(when),
    };
    setBusy(true);
    try {
      if (post) await api.put(`/publishing/posts/${post.id}`, body);
      else await api.post("/publishing/posts", { ...body, video_id: video?.id });
      notify(editing ? "Schedule updated." : `Scheduled for ${at.toLocaleString()}.`);
      onOpenChange(false);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the schedule.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{editing ? "Edit scheduled post" : "Schedule YouTube publishing"}</DialogTitle>
          <DialogDescription>
            The video is uploaded to your channel automatically at the chosen time — no manual step needed.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="space-y-1">
            <Label className="text-xs">YouTube channel</Label>
            {usable.length === 0 ? (
              <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                No connected channel. Open the “YouTube” tab and connect one first.
              </p>
            ) : (
              <Select value={channelId} onValueChange={setChannelId}>
                <SelectTrigger><SelectValue placeholder="Select a channel" /></SelectTrigger>
                <SelectContent>
                  {usable.map((c) => <SelectItem key={c.id} value={c.id}>{c.title || c.channel_id}</SelectItem>)}
                </SelectContent>
              </Select>
            )}
          </div>

          <div className="space-y-1">
            <Label className="text-xs">Publish date &amp; time <span className="text-muted-foreground">({tz})</span></Label>
            <Input type="datetime-local" value={when} min={toLocalInput(null, 60_000)} onChange={(e) => setWhen(e.target.value)} />
          </div>

          <div className="space-y-1">
            <Label className="text-xs">Title <span className="text-muted-foreground">({title.length}/100)</span></Label>
            <Input value={title} maxLength={100} onChange={(e) => setTitle(e.target.value)} />
          </div>

          <div className="space-y-1">
            <Label className="text-xs">Description</Label>
            <Textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>

          <div className="space-y-1">
            <Label className="text-xs">Tags (comma separated)</Label>
            <Input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="sneakers, running shoes, review" />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label className="text-xs">Visibility</Label>
              <Select value={privacy} onValueChange={(v) => setPrivacy(v as Privacy)}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="public">Public</SelectItem>
                  <SelectItem value="unlisted">Unlisted</SelectItem>
                  <SelectItem value="private">Private</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label className="text-xs">Category</Label>
              <Select value={category} onValueChange={setCategory}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {CATEGORIES.map((c) => <SelectItem key={c.id} value={c.id}>{c.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>
          {post && post.status !== "scheduled" ? (
            <p className="text-[11px] text-muted-foreground">Saving with a new date puts this post back in the schedule.</p>
          ) : null}
          {error ? <p className="text-xs text-red-600">{error}</p> : null}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Cancel</Button>
          <Button className="bg-indigo-600 hover:bg-indigo-700" onClick={submit} disabled={busy || usable.length === 0}>
            {busy ? "Saving…" : editing ? "Save changes" : "Schedule"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
