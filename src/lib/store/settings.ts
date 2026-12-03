import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface SettingsState {
  // The root layout sets data-eink on <html> from this preference. CSS also
  // detects slow refresh or monochrome displays independently of this switch.
  eink: boolean;
  setEink: (v: boolean) => void;
}

export const useSettingsStore = create<SettingsState>()(
  persist(
    (set) => ({
      eink: false,
      setEink: (v) => set({ eink: v }),
    }),
    { name: 'moke-settings' }
  )
);
