import { expect, test } from "@playwright/test";

/**
 * A03 前端 E2E：产品资料页真实闭环。
 * 1. 用 Bearer 调 /session/launch 拿一次性 nonce，经 #nonce= 完成浏览器会话交换；
 * 2. 上传 reference/产品资料.xlsx → 预览 62 新增 → 提交 → 断言 62 条、15 品类；
 * 3. 在表格上直接 Ctrl+V 粘贴 3 行含前导零 SKU 的数据 → 保存（preview-rows + commit）→ 断言落库且可搜索；
 * 4. 再次粘贴相同数据 → 预览 unchanged=3、insert=0，提交后总数仍为 65（不新增）。
 */

const BACKEND = "http://127.0.0.1:8765";
const OWNER_TOKEN = "e2e-owner-token-0123456789";

const PASTE_TEXT = [
  "UI测试品类\t测试产品甲\t001234",
  "UI测试品类\t测试产品乙\t001235",
  "UI测试品类\t测试产品丙\t001236",
].join("\n");

async function dispatchPaste(page: import("@playwright/test").Page, text: string): Promise<void> {
  await page.evaluate((payload) => {
    const target = document.querySelector('[data-testid="product-grid"]');
    if (!target) throw new Error("product grid not found");
    const transfer = new DataTransfer();
    transfer.setData("text/plain", payload);
    const event = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "clipboardData", { value: transfer });
    target.dispatchEvent(event);
  }, text);
}

test("产品资料：导入 62 行 / 15 品类，粘贴前导零 SKU 并幂等重贴", async ({ page, request }) => {
  // 1. Bearer 生成一次性 nonce，浏览器用 #nonce= 交换会话 cookie + CSRF
  const launch = await request.post(`${BACKEND}/api/v1/session/launch`, {
    headers: { Authorization: `Bearer ${OWNER_TOKEN}` },
  });
  expect(launch.ok()).toBeTruthy();
  const launchBody = (await launch.json()) as { data: { nonce: string } };
  const nonce = launchBody.data.nonce;

  await page.goto(`/#nonce=${nonce}`);
  await expect(page.getByTestId("auth-status")).toContainText("已认证");
  // 默认首页为工作台；从左侧导航进入产品资料页
  await page.getByTestId("nav-products").click();
  await expect(page).toHaveURL(/\/products$/);
  await expect(page.getByTestId("auth-status")).toContainText("已认证");
  await expect(page.getByTestId("health-status")).toContainText("服务正常");

  // 2. 上传真实产品资料 XLSX → 预览 62 新增 → 提交
  await page.getByTestId("file-input").setInputFiles("../reference/产品资料.xlsx");
  const dialog = page.getByTestId("preview-dialog");
  await expect(dialog).toBeVisible();
  await expect(page.getByTestId("count-insert")).toHaveText("62");
  await expect(page.getByTestId("count-error")).toHaveText("0");
  await expect(page.getByTestId("count-conflict")).toHaveText("0");
  await dialog.getByTestId("commit-button").click();
  await expect(page.getByTestId("toast").last()).toContainText("提交完成");
  await expect(page.getByTestId("preview-dialog")).toBeHidden();
  await expect(page.getByTestId("product-total")).toHaveText("62");
  await expect(page.getByTestId("category-total")).toHaveText("15");

  // 3. 直接粘贴 3 行（含前导零 SKU）→ 保存 → 提交
  const grid = page.getByTestId("product-grid");
  await grid.click();
  await dispatchPaste(page, PASTE_TEXT);
  await expect(page.getByTestId("draft-count")).toHaveText("3");
  await page.getByTestId("save-button").click();
  await expect(page.getByTestId("preview-dialog")).toBeVisible();
  await expect(page.getByTestId("count-insert")).toHaveText("3");
  await page.getByTestId("preview-dialog").getByTestId("commit-button").click();
  await expect(page.getByTestId("toast").last()).toContainText("提交完成");
  await expect(page.getByTestId("product-total")).toHaveText("65");

  // 落库校验（直连 API，使用 Bearer）
  const apiCheck = await request.get(`${BACKEND}/api/v1/products?q=001234`, {
    headers: { Authorization: `Bearer ${OWNER_TOKEN}` },
  });
  expect(apiCheck.ok()).toBeTruthy();
  const apiBody = (await apiCheck.json()) as {
    data: { total: number; items: { sku_code: string; product_name: string }[] };
  };
  expect(apiBody.data.items[0]?.sku_code).toBe("001234");
  expect(apiBody.data.items[0]?.product_name).toBe("测试产品甲");

  // 页面搜索可定位到新 SKU
  await page.getByTestId("product-search").fill("001234");
  await expect(page.locator(".sheet-row").filter({ hasText: "测试产品甲" })).toBeVisible();
  await expect(page.locator(".sheet-row").filter({ hasText: "测试产品甲" })).toContainText("001234");
  await page.getByTestId("product-search").fill("");

  // 4. 再次粘贴相同数据：insert=0 / unchanged=3，提交后不新增
  await grid.click();
  await dispatchPaste(page, PASTE_TEXT);
  await expect(page.getByTestId("draft-count")).toHaveText("3");
  await page.getByTestId("save-button").click();
  await expect(page.getByTestId("count-insert")).toHaveText("0");
  await expect(page.getByTestId("count-unchanged")).toHaveText("3");
  await page.getByTestId("preview-dialog").getByTestId("commit-button").click();
  await expect(page.getByTestId("toast").last()).toContainText("提交完成");
  await expect(page.getByTestId("product-total")).toHaveText("65");

  const finalProducts = await request.get(`${BACKEND}/api/v1/products?limit=100`, {
    headers: { Authorization: `Bearer ${OWNER_TOKEN}` },
  });
  const finalBody = (await finalProducts.json()) as { data: { total: number } };
  expect(finalBody.data.total).toBe(65);
});
