import { create } from "zustand";
import type { PublicAppConfig } from "../api/types";

const LLM_STORAGE_KEY = "ait_byok_llm_key";
const STT_STORAGE_KEY = "ait_byok_stt_key";

function readSessionStorage(key: string): string {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) {
      return "";
    }
    return window.sessionStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function writeSessionStorage(key: string, value: string): void {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) {
      return;
    }
    const trimmed = value.trim();
    if (trimmed) {
      window.sessionStorage.setItem(key, trimmed);
    } else {
      window.sessionStorage.removeItem(key);
    }
  } catch {
    // Bỏ qua nếu trình duyệt chặn sessionStorage (chế độ riêng tư nghiêm ngặt).
  }
}

interface ByokState {
  llmApiKey: string;
  sttApiKey: string;
  appConfig: PublicAppConfig | null;
  setLlmApiKey: (value: string) => void;
  setSttApiKey: (value: string) => void;
  setAppConfig: (config: PublicAppConfig) => void;
  clearKeys: () => void;
}

/** Lưu khóa API của người dùng trong RAM + sessionStorage (chỉ sống trong tab hiện tại, tự xóa khi đóng tab). */
export const useByokStore = create<ByokState>((set) => ({
  llmApiKey: readSessionStorage(LLM_STORAGE_KEY),
  sttApiKey: readSessionStorage(STT_STORAGE_KEY),
  appConfig: null,

  setLlmApiKey: (value) => {
    writeSessionStorage(LLM_STORAGE_KEY, value);
    set({ llmApiKey: value });
  },

  setSttApiKey: (value) => {
    writeSessionStorage(STT_STORAGE_KEY, value);
    set({ sttApiKey: value });
  },

  setAppConfig: (appConfig) => set({ appConfig }),

  clearKeys: () => {
    writeSessionStorage(LLM_STORAGE_KEY, "");
    writeSessionStorage(STT_STORAGE_KEY, "");
    set({ llmApiKey: "", sttApiKey: "" });
  },
}));
