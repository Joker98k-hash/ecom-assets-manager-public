/** E2E 运行在 Node 中：这里声明测试需要的最小 Node 内置模块类型（项目未安装 @types/node）。 */
declare module "node:fs" {
  export function mkdirSync(path: string, options?: { recursive?: boolean }): void;
  export function readFileSync(path: string): Uint8Array<ArrayBuffer>;
  export function statSync(path: string): { size: number; isFile(): boolean };
  export function existsSync(path: string): boolean;
}

declare module "node:path" {
  export function resolve(...parts: string[]): string;
}

declare const process: {
  cwd(): string;
  env: Record<string, string | undefined>;
};

declare const Buffer: {
  from(data: Uint8Array): unknown;
};
