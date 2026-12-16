// İngilizce sözlük (kaynak dil): ad alanı dosyalarının birleşimi. `MessageKey` buradan türetilir.
import { buildEn } from "./messages/build.en";
import { connectionsEn } from "./messages/connections.en";
import { filesEn } from "./messages/files.en";
import { labEn } from "./messages/lab.en";
import { sessionEn } from "./messages/session.en";
import { shellEn } from "./messages/shell.en";
import { systemEn } from "./messages/system.en";

export const en = { ...shellEn, ...buildEn, ...sessionEn, ...labEn, ...systemEn, ...connectionsEn, ...filesEn } as const;

export type MessageKey = keyof typeof en;
