// Types + helpers for the Video Publishing module (/api/v1/publishing/*)

export type PostStatus = "scheduled" | "processing" | "published" | "failed" | "cancelled";
export type VideoStatus = "uploading" | "generating" | "ready" | "failed";
export type Privacy = "public" | "unlisted" | "private";

export interface PubOverview {
  counts: Record<PostStatus, number>;
  videos: number;
  projects: number;
  channels: number;
  storage: "r2" | "local" | "unconfigured";
  ffmpeg: boolean;
  youtube_configured: boolean;
  publisher_enabled: boolean;
  max_video_mb: number;
}

export interface PubImage {
  id: string;
  filename: string;
  angle: string;
  position: number;
  size_bytes: number;
  url: string;
}

export interface PubProject {
  id: string;
  name: string;
  product_name: string;
  description: string;
  category: string;
  product_url: string;
  tags: string[];
  image_count: number;
  video_count: number;
  images: PubImage[];
  created_at: string | null;
}

export interface PubVideo {
  id: string;
  project_id: string | null;
  title: string;
  description: string;
  tags: string[];
  privacy: Privacy;
  category_id: string;
  source: "upload" | "generated";
  status: VideoStatus;
  error: string;
  filename: string;
  size_bytes: number;
  duration_seconds: number | null;
  preview_url: string | null;
  thumbnail_url: string | null;
  created_at: string | null;
}

export interface PubChannel {
  id: string;
  channel_id: string;
  title: string;
  thumbnail_url: string;
  status: "connected" | "reauth_required";
  connected_at: string | null;
}

export interface PubYouTubeStatus {
  configured: boolean;
  missing: string[];
  redirect_uri: string;
  scopes: string[];
  channels: PubChannel[];
}

export interface PubPost {
  id: string;
  video_id: string | null;
  channel_id: string | null;
  channel_title: string;
  title: string;
  description: string;
  tags: string[];
  privacy: Privacy;
  category_id: string;
  scheduled_at: string;
  run_at: string;
  status: PostStatus;
  attempts: number;
  error: string;
  warning: string;
  published_at: string | null;
  youtube_video_id: string;
  youtube_url: string;
  video_filename: string | null;
  created_at: string | null;
}

export interface PubData {
  overview: PubOverview | null;
  projects: PubProject[];
  videos: PubVideo[];
  posts: PubPost[];
  yt: PubYouTubeStatus | null;
}

export interface Notify {
  (message: string, kind?: "ok" | "error"): void;
}

// YouTube video categories that make sense for product promos
export const CATEGORIES: Array<{ id: string; label: string }> = [
  { id: "22", label: "People & Blogs" },
  { id: "26", label: "Howto & Style" },
  { id: "24", label: "Entertainment" },
  { id: "28", label: "Science & Technology" },
  { id: "27", label: "Education" },
  { id: "19", label: "Travel & Events" },
  { id: "17", label: "Sports" },
  { id: "20", label: "Gaming" },
  { id: "10", label: "Music" },
  { id: "2", label: "Autos & Vehicles" },
];

export const ANGLES = ["Front", "Back", "Left side", "Right side", "Top", "Bottom", "Close-up", "In use", "Other"];

export function parseTags(text: string): string[] {
  return text.split(",").map((t) => t.trim()).filter(Boolean);
}

export function fmtBytes(n: number): string {
  if (!n) return "—";
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

export function fmtDuration(sec: number | null): string {
  if (!sec) return "";
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

/** ISO string -> value for <input type="datetime-local"> in the browser's timezone. */
export function toLocalInput(iso?: string | null, defaultOffsetMs = 3600_000): string {
  const base = iso ? new Date(iso) : new Date(Date.now() + defaultOffsetMs);
  if (!iso) base.setMinutes(0, 0, 0);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${base.getFullYear()}-${p(base.getMonth() + 1)}-${p(base.getDate())}T${p(base.getHours())}:${p(base.getMinutes())}`;
}

export function localInputToIso(value: string): string {
  return new Date(value).toISOString();
}

export const STATUS_STYLE: Record<PostStatus, string> = {
  scheduled: "bg-sky-100 text-sky-800",
  processing: "bg-amber-100 text-amber-800",
  published: "bg-emerald-100 text-emerald-800",
  failed: "bg-red-100 text-red-800",
  cancelled: "bg-stone-100 text-stone-600",
};

export const STATUS_LABEL: Record<PostStatus, string> = {
  scheduled: "Scheduled",
  processing: "Uploading",
  published: "Published",
  failed: "Failed",
  cancelled: "Cancelled",
};
