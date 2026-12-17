// One JSON object per line on stdout, as whoami's slog does. Callers pass
// reasons and codes, never a token or a request body (ADR 0007, item 12).
type Fields = Record<string, string | number | boolean | undefined>;

function write(level: string, msg: string, fields: Fields): void {
  process.stdout.write(JSON.stringify({ time: new Date().toISOString(), level, msg, ...fields }) + "\n");
}

export const log = {
  info: (msg: string, fields: Fields = {}) => write("INFO", msg, fields),
  warn: (msg: string, fields: Fields = {}) => write("WARN", msg, fields),
  error: (msg: string, fields: Fields = {}) => write("ERROR", msg, fields),
};
