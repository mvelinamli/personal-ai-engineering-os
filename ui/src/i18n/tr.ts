// Türkçe sözlük: `en` ile aynı anahtar kümesini sağlamak zorundadır (eksik anahtar derleme hatasıdır).
import { buildTr } from "./messages/build.tr";
import { connectionsTr } from "./messages/connections.tr";
import { filesTr } from "./messages/files.tr";
import { labTr } from "./messages/lab.tr";
import { sessionTr } from "./messages/session.tr";
import { shellTr } from "./messages/shell.tr";
import { systemTr } from "./messages/system.tr";
import type { MessageKey } from "./en";

export const tr: Record<MessageKey, string> = { ...shellTr, ...buildTr, ...sessionTr, ...labTr, ...systemTr, ...connectionsTr, ...filesTr };
