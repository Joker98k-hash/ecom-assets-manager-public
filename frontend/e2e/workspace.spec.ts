import { expect, test } from "@playwright/test";
import type { APIRequestContext, Page } from "@playwright/test";
import { mkdirSync, readFileSync, statSync } from "node:fs";
import { resolve } from "node:path";

/**
 * A06 工作台 E2E：真实图片（Pillow 预生成 900x900 / 1464x600 / 600x1000 / 1200x900 / 600x1000）
 * 经真实 /assets/uploads 上传；覆盖四项独立筛选、真实宽高比 DOM bounding box、普通/A+ 独立布局、
 * 设置持久化（reload 后恢复）、窄屏 900px、共享组 split 预演与提交，并输出验收截图。
 */

const BACKEND = "http://127.0.0.1:8765";
const API = `${BACKEND}/api/v1`;
const TOKEN = "e2e-owner-token-0123456789";
const SCREENSHOTS = resolve(process.cwd(), "..", "artifacts", "screenshots");
const FIXTURES = resolve(process.cwd(), "e2e", "fixtures");

const ASIN_A = "B0E2ETEST1";
const ASIN_B = "B0E2ETEST2";

interface SeedResult {
  sceneAId: string;
  setAId: string;
  setBId: string;
  setCId: string;
  categoryId: string;
  skuAId: string;
  skuBId: string;
  dims: Record<string, { w: number; h: number }>;
  setALabel: string;
}

let api: APIRequestContext;
let seed: SeedResult;

const delay = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));

async function post<T>(request: APIRequestContext, path: string, data: unknown): Promise<T> {
  const response = await request.post(`${API}${path}`, { data });
  const body = (await response.json()) as { ok: boolean; data?: T; error?: unknown };
  if (!response.ok() || body.ok !== true) {
    throw new Error(`POST ${path} 失败：${response.status()} ${JSON.stringify(body)}`);
  }
  return body.data as T;
}

async function get<T>(request: APIRequestContext, path: string): Promise<T> {
  const response = await request.get(`${API}${path}`);
  const body = (await response.json()) as { ok: boolean; data?: T };
  if (!response.ok() || body.ok !== true) {
    throw new Error(`GET ${path} 失败：${response.status()} ${JSON.stringify(body)}`);
  }
  return body.data as T;
}

/** 预演 → 提交（对「预览响应先于 DB commit」的短暂竞态做有限重试）。 */
async function previewAndCommit<T = Record<string, unknown>>(
  request: APIRequestContext,
  operation: string,
  payload: Record<string, unknown>,
): Promise<T> {
  const preview = await post<{ plan_id: string; can_apply: boolean; conflicts: unknown[] }>(
    request,
    "/operations/preview",
    { operation, payload },
  );
  if (!preview.can_apply) {
    throw new Error(`预演不可提交：${operation} ${JSON.stringify(preview.conflicts)}`);
  }
  let lastBody: unknown = null;
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const response = await request.post(`${API}/operations/${preview.plan_id}/commit`, { data: { confirm: true } });
    const body = (await response.json()) as { ok: boolean; data?: { result: T }; error?: { code?: string } };
    if (response.ok() && body.ok) return (body.data as { result: T }).result;
    lastBody = body;
    if (response.status() === 404 && body.error?.code === "PLAN_NOT_FOUND") {
      await delay(200);
      continue;
    }
    throw new Error(`提交 ${operation} 失败：${response.status()} ${JSON.stringify(body)}`);
  }
  throw new Error(`提交 ${operation} 失败（重试耗尽）：${JSON.stringify(lastBody)}`);
}

async function uploadFixture(request: APIRequestContext, fixtureName: string) {
  void request;
  const bytes = readFileSync(resolve(FIXTURES, fixtureName));
  // 使用 Node 原生 FormData + fetch 上传真实文件（Playwright multipart 在当前版本对数组字段有兼容问题）
  const form = new FormData();
  form.append("files", new Blob([bytes], { type: "image/png" }), fixtureName);
  form.append("initial_status", "library");
  const response = await fetch(`${API}/assets/uploads`, {
    method: "POST",
    headers: { Authorization: `Bearer ${TOKEN}` },
    body: form,
  });
  const body = (await response.json()) as {
    ok: boolean;
    data?: { items: { asset_id: string }[]; asset_ids: string[]; failed: unknown[] };
  };
  if (!response.ok || body.ok !== true) {
    throw new Error(`上传 ${fixtureName} 失败：${response.status} ${JSON.stringify(body)}`);
  }
  if ((body.data?.failed.length ?? 1) > 0) throw new Error(`上传 ${fixtureName} 失败：${JSON.stringify(body.data?.failed)}`);
  return body.data as { items: { asset_id: string }[]; asset_ids: string[]; failed: unknown[] };
}

async function login(page: Page): Promise<void> {
  const launch = await post<{ nonce: string }>(api, "/session/launch", undefined);
  await page.goto(`/#nonce=${launch.nonce}`);
  await expect(page.getByTestId("auth-status")).toContainText("已认证");
  await expect(page.getByTestId("workspace-page")).toBeVisible();
}

async function columnCount(page: Page, selector: string): Promise<number> {
  return page.evaluate((target) => {
    const element = document.querySelector(target);
    if (!element) return 0;
    const template = getComputedStyle(element).gridTemplateColumns;
    return template.split(" ").filter((part) => part.trim() !== "").length;
  }, selector);
}

/** 断言图片 DOM bounding box 宽高比 == display 宽高比（容差 2px），且不裁切、标题不压缩图像。 */
async function assertAspectImage(
  page: Page,
  imageSelector: string,
  displayWidth: number,
  displayHeight: number,
): Promise<{ width: number; height: number }> {
  const image = page.locator(imageSelector).first();
  await image.scrollIntoViewIfNeeded();
  await expect
    .poll(async () => image.evaluate((element) => {
      const img = element as HTMLImageElement;
      return img.complete && img.naturalWidth > 0;
    }))
    .toBe(true);
  const box = await image.boundingBox();
  expect(box, `图片 box 不存在：${imageSelector}`).not.toBeNull();
  const expectedHeight = (box as { width: number }).width * (displayHeight / displayWidth);
  expect(Math.abs((box as { height: number }).height - expectedHeight)).toBeLessThanOrEqual(2);
  const styles = await image.evaluate((element) => {
    const img = element as HTMLImageElement;
    const computed = getComputedStyle(img);
    return { objectFit: computed.objectFit, naturalWidth: img.naturalWidth, naturalHeight: img.naturalHeight };
  });
  expect(styles.objectFit).not.toBe("cover");
  expect(Math.abs(styles.naturalWidth / styles.naturalHeight - displayWidth / displayHeight)).toBeLessThan(0.01);
  return { width: (box as { width: number }).width, height: (box as { height: number }).height };
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ playwright }) => {
  mkdirSync(SCREENSHOTS, { recursive: true });
  api = await playwright.request.newContext({ baseURL: API, extraHTTPHeaders: { Authorization: `Bearer ${TOKEN}` } });

  // 1) 两个 SKU（真实产品导入 API）
  const batch = await post<{ id: string }>(api, "/product-imports/preview-rows", {
    rows: [
      { category: "E2E品类", product_name: "E2E产品甲", sku_code: "E2E001" },
      { category: "E2E品类", product_name: "E2E产品乙", sku_code: "E2E002" },
    ],
    mode: "upsert",
    source_kind: "table_edit",
  });
  await delay(150);
  let committed = false;
  for (let attempt = 0; attempt < 5 && !committed; attempt += 1) {
    const response = await api.post(`${API}/product-imports/${batch.id}/commit`, {
      data: { mode: "upsert", confirm: true },
    });
    const body = (await response.json()) as { ok: boolean; error?: { code?: string } };
    if (response.ok() && body.ok) committed = true;
    else if (body.error?.code === "BATCH_NOT_FOUND") await delay(150);
    else throw new Error(`导入提交失败：${response.status()} ${JSON.stringify(body)}`);
  }
  expect(committed).toBe(true);

  const products = await get<{ items: { id: string; sku_code: string; category_id: string }[] }>(api, "/products?limit=100");
  const productA = products.items.find((item) => item.sku_code === "E2E001");
  const productB = products.items.find((item) => item.sku_code === "E2E002");
  if (!productA || !productB) throw new Error("种子 SKU 缺失");

  // 2) 三个场景（其中 B2 用于未关联 ASIN 组）
  const sceneA = await post<{ id: string }>(api, "/scenes", { sku_id: productA.id, name: "场景A1" });
  const sceneB = await post<{ id: string }>(api, "/scenes", { sku_id: productB.id, name: "场景B1" });
  const sceneB2 = await post<{ id: string }>(api, "/scenes", { sku_id: productB.id, name: "场景B2" });

  // 3) 真实图片上传（Pillow 预生成混合尺寸）
  const uploaded: Record<string, string> = {};
  const dims: Record<string, { w: number; h: number }> = {};
  for (const name of [
    "normal_a_900x900.png",
    "normal_b_1464x600.png",
    "normal_c_600x1000.png",
    "ap_pc_1200x900.png",
    "ap_mobile_600x1000.png",
  ]) {
    const result = await uploadFixture(api, name);
    const assetId = result.asset_ids[0] as string;
    uploaded[name] = assetId;
    const detail = await get<{ display_width: number; display_height: number }>(api, `/assets/${assetId}`);
    dims[name] = { w: detail.display_width, h: detail.display_height };
  }

  // 4) 三个素材组
  const setA = await post<{ id: string }>(api, "/image-sets", { scene_id: sceneA.id, optional_label: "A组" });
  const setB = await post<{ id: string }>(api, "/image-sets", { scene_id: sceneB.id });
  const setC = await post<{ id: string }>(api, "/image-sets", { scene_id: sceneB2.id });

  // 5) A+ 模块（模块一 PC+Mobile 双端；模块二仅 PC，用于「缺 Mobile」提示）
  const moduleOne = await previewAndCommit<{ module_id: string }>(api, "ap_module.create", {
    set_id: setA.id,
    title: "A+ 模块一",
  });
  const moduleTwo = await previewAndCommit<{ module_id: string }>(api, "ap_module.create", {
    set_id: setA.id,
    title: "A+ 模块二",
  });

  // 6) 组内图片：普通 900x900 / 1464x600 + A+ 双端；模块二仅 PC
  await previewAndCommit(api, "asset_set.attach", {
    set_id: setA.id,
    assets: [
      { asset_id: uploaded["normal_a_900x900.png"], type: "main", title: "主图 900x900" },
      { asset_id: uploaded["normal_b_1464x600.png"], type: "extra", title: "配图 1464x600" },
      { asset_id: uploaded["ap_pc_1200x900.png"], type: "ap", module_id: moduleOne.module_id, device: "pc" },
      { asset_id: uploaded["ap_mobile_600x1000.png"], type: "ap", module_id: moduleOne.module_id, device: "mobile" },
      { asset_id: uploaded["ap_pc_1200x900.png"], type: "ap", module_id: moduleTwo.module_id, device: "pc" },
    ],
  });
  await previewAndCommit(api, "asset_set.attach", {
    set_id: setB.id,
    assets: [
      { asset_id: uploaded["normal_c_600x1000.png"], type: "main", title: "竖图 600x1000" },
      { asset_id: uploaded["normal_a_900x900.png"], type: "extra", title: "复用 900x900" },
    ],
  });

  // 7) ASIN：A 组共享两个，B 组一个；C 组保持未关联
  await previewAndCommit(api, "asin.assign", { set_id: setA.id, asins: [ASIN_A, ASIN_B] });
  await previewAndCommit(api, "asin.assign", { set_id: setB.id, asins: [ASIN_B] });

  seed = {
    sceneAId: sceneA.id,
    setAId: setA.id,
    setBId: setB.id,
    setCId: setC.id,
    categoryId: productA.category_id,
    skuAId: productA.id,
    skuBId: productB.id,
    dims,
    setALabel: "E2E001 · 场景A1",
  };
});

test.afterAll(async () => {
  await api.dispose();
  const required = [
    "workspace-1440x900.png",
    "workspace-900.png",
    "aplus-dual-1440.png",
    "workspace-split-preview.png",
  ];
  for (const name of required) {
    const file = resolve(SCREENSHOTS, name);
    const stats = statSync(file);
    expect(stats.isFile()).toBe(true);
    expect(stats.size).toBeGreaterThan(1000);
    console.log(`[screenshot] ${file} (${stats.size} bytes)`);
  }
});

test("工作台：四项独立筛选 + 真实宽高比 + 普通/A+ 布局 + 设置持久化", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page);
  await expect(page).toHaveURL(/\/workspace$/);

  // 四项筛选独立可用（上游未选时下游也不禁用）
  for (const testId of ["filter-category", "filter-scene", "filter-asin"]) {
    await expect(page.getByTestId(testId)).toBeVisible();
    await expect(page.getByTestId(testId)).toBeEnabled();
  }
  await expect(page.getByTestId("filter-sku-input")).toBeVisible();
  await expect(page.getByTestId("filter-sku-input")).toBeEnabled();

  // SKU 与产品名称同一搜索框，候选显示「SKU · 产品名称」
  await page.getByTestId("filter-sku-input").fill("E2E001");
  await page
    .getByTestId("filter-sku")
    .locator('[role="option"]')
    .filter({ hasText: "E2E001" })
    .first()
    .click();
  await expect(page.getByTestId("sku-selected")).toContainText("E2E001 · E2E产品甲");
  await expect(page.getByTestId("sets-total")).toContainText("共 1 个");
  await page.getByLabel("清除已选 SKU").click();
  await expect(page.getByTestId("sets-total")).toContainText("共 3 个");

  // 独立选择 ASIN（未选品类/SKU）
  await page.getByTestId("filter-asin").selectOption(ASIN_A);
  await expect(page.getByTestId("set-card")).toHaveCount(1);
  await expect(page.getByTestId("set-card")).toContainText("E2E001");
  await page.getByTestId("filter-asin").selectOption("__unassigned__");
  await expect(page.getByTestId("set-card")).toHaveCount(1);
  await expect(page.getByTestId("set-card")).toContainText("场景B2");
  await page.getByTestId("filter-reset").click();
  await expect(page.getByTestId("sets-total")).toContainText("共 3 个");

  // 打开共享组详情，断言真实宽高比（900x900 方图、1464x600 横图）
  await page.getByTestId("set-card").filter({ hasText: "E2E001" }).click();
  await expect(page.getByTestId("set-detail")).toBeVisible();
  await expect(page.getByTestId("detail-title")).toContainText("E2E001 · E2E产品甲");
  const mainBox = await assertAspectImage(
    page,
    '[data-testid="normal-grid-main"] [data-testid="sheet-image-img"]',
    seed.dims["normal_a_900x900.png"].w,
    seed.dims["normal_a_900x900.png"].h,
  );
  await assertAspectImage(
    page,
    '[data-testid="normal-grid-extra"] [data-testid="sheet-image-img"]',
    seed.dims["normal_b_1464x600.png"].w,
    seed.dims["normal_b_1464x600.png"].h,
  );
  // 标题在图片之外的独立区域，不压缩图像
  const firstCard = page.getByTestId("sheet-item").first();
  const imageBox = await firstCard.getByTestId("sheet-image-img").boundingBox();
  const titleBox = await firstCard.getByTestId("sheet-item-title").boundingBox();
  expect(imageBox).not.toBeNull();
  expect(titleBox).not.toBeNull();
  expect((titleBox as { y: number }).y).toBeGreaterThanOrEqual((imageBox as { y: number }).y + (imageBox as { height: number }).height - 1);

  // 普通 6 列 / A+ 3 列（默认来自 /settings）
  await expect.poll(() => columnCount(page, '[data-testid="normal-grid-main"]')).toBe(6);
  await expect.poll(() => columnCount(page, '[data-testid="ap-modules-grid"]')).toBe(3);
  // A+ PC/Mobile 双端真实比例 + 缺端提示
  await assertAspectImage(
    page,
    '[data-testid="ap-end-pc"] [data-testid="ap-end-image-pc-img"]',
    seed.dims["ap_pc_1200x900.png"].w,
    seed.dims["ap_pc_1200x900.png"].h,
  );
  await assertAspectImage(
    page,
    '[data-testid="ap-end-mobile"] [data-testid="ap-end-image-mobile-img"]',
    seed.dims["ap_mobile_600x1000.png"].w,
    seed.dims["ap_mobile_600x1000.png"].h,
  );
  await expect(page.getByTestId("ap-missing-mobile")).toBeVisible();
  await page.getByTestId("aplus-section").scrollIntoViewIfNeeded();
  await page.getByTestId("aplus-section").screenshot({ path: resolve(SCREENSHOTS, "aplus-dual-1440.png") });

  // 1440x900 完整工作台截图（回到页面顶部，包含四项筛选与素材组）
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: resolve(SCREENSHOTS, "workspace-1440x900.png") });

  // 设置持久化：普通 4 列 / A+ 2 列，刷新后恢复
  await page.getByTestId("detail-layout").click();
  await expect(page.getByTestId("layout-settings")).toBeVisible();
  await page.getByTestId("normal-columns").fill("4");
  await page.getByTestId("normal-target-width").fill("200");
  await page.getByTestId("ap-columns").fill("2");
  await page.getByTestId("layout-save").click();
  await expect(page.getByTestId("layout-settings")).toBeHidden();
  await page.reload();
  await expect(page.getByTestId("set-detail")).toBeVisible();
  await expect.poll(() => columnCount(page, '[data-testid="normal-grid-main"]')).toBe(4);
  await expect.poll(() => columnCount(page, '[data-testid="ap-modules-grid"]')).toBe(2);
  const wideBox = await assertAspectImage(
    page,
    '[data-testid="normal-grid-main"] [data-testid="sheet-image-img"]',
    seed.dims["normal_a_900x900.png"].w,
    seed.dims["normal_a_900x900.png"].h,
  );
  expect(wideBox.width).toBeGreaterThan(mainBox.width);
  const settings = await get<{ view_defaults: { normal: { columns: number; target_width_px: number }; ap: { columns: number } } }>(
    api,
    "/settings",
  );
  expect(settings.view_defaults.normal.columns).toBe(4);
  expect(settings.view_defaults.normal.target_width_px).toBe(200);
  expect(settings.view_defaults.ap.columns).toBe(2);
  console.log(
    `[settings] reload 后 normal.columns=${settings.view_defaults.normal.columns} target=${settings.view_defaults.normal.target_width_px}px ap.columns=${settings.view_defaults.ap.columns}`,
  );

  // 自动密度模式：渲染列数与配置一致
  await page.getByTestId("detail-layout").click();
  await page.getByTestId("normal-mode").selectOption("auto");
  await page.getByTestId("normal-min-card").fill("300");
  await page.getByTestId("layout-save").click();
  await expect(page.getByTestId("layout-settings")).toBeHidden();
  await page.reload();
  await expect(page.getByTestId("set-detail")).toBeVisible();
  await expect(page.getByTestId("normal-grid-main")).toBeVisible();
  const autoExpected = await page.evaluate(() => {
    const element = document.querySelector('[data-testid="normal-grid-main"]');
    if (!element) return 0;
    const rect = element.getBoundingClientRect();
    const gap = Number.parseFloat(getComputedStyle(element).columnGap) || 12;
    return Math.max(1, Math.floor((rect.width + gap) / (300 + gap)));
  });
  await expect.poll(() => columnCount(page, '[data-testid="normal-grid-main"]')).toBe(autoExpected);
  console.log(`[settings] auto 模式实际列数=${autoExpected}（与自动密度计算一致）`);

  // 恢复默认，避免影响后续测试
  await page.getByTestId("detail-layout").click();
  await page.getByTestId("normal-mode").selectOption("columns");
  await page.getByTestId("normal-columns").fill("6");
  await page.getByTestId("normal-target-width").fill("170");
  await page.getByTestId("normal-min-card").fill("100");
  await page.getByTestId("ap-columns").fill("3");
  await page.getByTestId("layout-save").click();
  await expect(page.getByTestId("layout-settings")).toBeHidden();
});

test("窄屏 900px：四项筛选可见可操作 + 图片四角完整 + A+ 双端堆叠", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 900 });
  await login(page);

  for (const testId of ["filter-category", "filter-scene", "filter-asin", "filter-sku-input"]) {
    await expect(page.getByTestId(testId)).toBeVisible();
  }
  await expect(page.getByTestId("filter-category")).toBeEnabled();
  await page.getByTestId("filter-category").selectOption(seed.categoryId);
  await expect(page.getByTestId("sets-total")).toContainText("共 3 个");
  await page.getByTestId("filter-scene").selectOption(seed.sceneAId);
  await expect(page.getByTestId("sets-total")).toContainText("共 1 个");
  await page.getByTestId("filter-reset").click();

  await page.getByTestId("set-card").filter({ hasText: "E2E001" }).click();
  await expect(page.getByTestId("set-detail")).toBeVisible();
  await assertAspectImage(
    page,
    '[data-testid="normal-grid-main"] [data-testid="sheet-image-img"]',
    seed.dims["normal_a_900x900.png"].w,
    seed.dims["normal_a_900x900.png"].h,
  );
  await assertAspectImage(
    page,
    '[data-testid="normal-grid-extra"] [data-testid="sheet-image-img"]',
    seed.dims["normal_b_1464x600.png"].w,
    seed.dims["normal_b_1464x600.png"].h,
  );
  const apEndColumns = await page.evaluate(() => {
    const element = document.querySelector('[data-testid^="ap-module-ends-"]');
    return element ? getComputedStyle(element).gridTemplateColumns.split(" ").filter(Boolean).length : 0;
  });
  expect(apEndColumns).toBe(1);
  await page.screenshot({ path: resolve(SCREENSHOTS, "workspace-900.png"), fullPage: true });
});

test("共享组 split：预演显示受影响 ASIN，提交后原组/新组 ASIN 正确", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page);
  await page.getByTestId("set-card").filter({ hasText: "E2E001" }).click();
  await expect(page.getByTestId("set-detail")).toBeVisible();
  await expect(page.getByTestId("detail-asins")).toContainText(ASIN_A);
  await expect(page.getByTestId("detail-asins")).toContainText(ASIN_B);

  // 新建 A+ 模块 → 共享组必须先明确 shared_policy
  await page.getByTestId("ap-create-module").click();
  const createDialog = page.getByTestId("ap-module-create-dialog");
  await expect(createDialog).toBeVisible();
  await createDialog.locator("input").first().fill("共享拆分模块");
  await createDialog.getByRole("button", { name: "预演并确认" }).click();
  const opDialog = page.getByTestId("op-dialog");
  await expect(opDialog).toBeVisible();
  await expect(page.getByTestId("shared-scope")).toBeVisible();
  // 新交互（任务1）：共享组未明确范围前不发起预演，直接禁用提交并提示范围
  await expect(page.getByTestId("op-commit-button")).toBeDisabled();
  await expect(page.getByTestId("op-preview")).toHaveCount(0);

  await page.getByTestId("shared-policy-split").check();
  await page.getByTestId(`shared-asin-${ASIN_A}`).check();
  await page.getByTestId("op-preview-button").click();
  await expect(page.getByTestId("op-can-apply")).toContainText("可以提交");
  await expect(page.getByTestId(`op-affected-asin-${ASIN_A}`)).toBeVisible();
  await expect(page.getByTestId(`op-affected-asin-${ASIN_B}`)).toHaveCount(0);
  await page.screenshot({ path: resolve(SCREENSHOTS, "workspace-split-preview.png") });

  await page.getByTestId("op-commit-button").click();
  await expect(page.getByTestId("toast").last()).toContainText("拆分");

  // API 校验：原组仅剩 ASIN_B，新组仅含 ASIN_A（同场景）
  const sets = await get<{ items: { id: string; scene_id: string; asins: string[]; ap_module_count: number }[] }>(
    api,
    "/image-sets?limit=100",
  );
  const original = sets.items.find((item) => item.id === seed.setAId);
  expect(original).toBeDefined();
  expect(original?.asins).toEqual([ASIN_B]);
  const splitSet = sets.items.find(
    (item) => item.id !== seed.setAId && item.scene_id === seed.sceneAId && item.asins.includes(ASIN_A),
  );
  expect(splitSet).toBeDefined();
  expect(splitSet?.asins).toEqual([ASIN_A]);
  expect((splitSet?.ap_module_count ?? 0)).toBeGreaterThanOrEqual(2);

  // UI 详情同步：原组不再显示 ASIN_A
  await expect(page.getByTestId("detail-asins")).toContainText(ASIN_B);
  await expect(page.getByTestId("detail-asins")).not.toContainText(ASIN_A);
});

test("A+ 缺端补图：添加移动端图会打开锁定的对话框", async ({ page }) => {
  const module = await previewAndCommit<{ module_id: string }>(api, "ap_module.create", {
    set_id: seed.setCId,
    title: "补图模块",
  });
  const desktop = await uploadFixture(api, "ap_pc_1200x900.png");
  await previewAndCommit(api, "asset_set.attach", {
    set_id: seed.setCId,
    assets: [{ asset_id: desktop.asset_ids[0], type: "ap", module_id: module.module_id, device: "pc" }],
  });
  await login(page);
  await page.goto(`/workspace?set=${seed.setCId}`);

  await page.getByTestId("ap-add-mobile").click();
  // 修复点：此前该按钮的回调没有从 WorkspacePage 传下来，点击完全无反应
  await expect(page.getByTestId("attach-ap-device")).toHaveValue("mobile");
  await expect(page.getByTestId("attach-type")).toHaveValue("ap");
  await expect(page.getByTestId("attach-type")).toBeDisabled();
});

test("快速上传：参考图页可直接上传，不必登记 SKU/场景", async ({ page }) => {
  await login(page);
  await page.goto("/references");
  const shot = resolve(FIXTURES, "quick-ref.png");
  await page.screenshot({ path: shot });
  await page.getByTestId("library-quick-upload-input").setInputFiles(shot);
  await expect(page.getByText(/已上传 \d+ 张到参考图/)).toBeVisible({ timeout: 15000 });
  await expect
    .poll(
      async () => {
        const data = await get<{ items: { original_name: string; status: string }[] }>(
          api,
          "/assets?status=reference&limit=100",
        );
        return data.items.some((item) => item.original_name === "quick-ref.png" && item.status === "reference");
      },
      { timeout: 15000 },
    )
    .toBe(true);
});
