// Yol yardımcıları: POSIX ve Windows ayırıcılarını birlikte destekler.
const SEP = /[\\/]/;
const TRAILING = /[\\/]+$/;
const ABSOLUTE = /^([A-Za-z]:)?[\\/]/;

/** Son yol bileşeni (sondaki ayırıcılar yok sayılır). */
export const baseName = (p: string): string => p.replace(TRAILING, "").split(SEP).pop() ?? p;

/** POSIX `/…`, Windows `C:\…`/`C:/…` veya `\\sunucu` biçiminde mutlak yol mu? */
export const isAbsolutePath = (p: string): boolean => ABSOLUTE.test(p);
