# README 이미지 원본

`docs/readme/banner.png`, `docs/readme/architecture.png`를 만드는 HTML 원본입니다.

| 파일 | 만드는 이미지 | 크기 |
| --- | --- | --- |
| `banner.html` | `banner.png` | 1280×420 (2배로 저장) |
| `architecture.html` | `architecture.png` | 1600×1060 (2배로 저장) |

- 로고는 `icons/`에 있습니다.
- 글꼴은 `fonts/`의 Pretendard를 씁니다. 인터넷 없이도 같은 모양으로 나옵니다.
- 마스코트는 `services/frontend/src/components/MascotMark.vue`의 밝은 입체 버전을 옮겨 왔습니다.

## 고치고 다시 뽑기 (Windows · macOS 공통)

1. HTML을 크롬으로 열어 보면서 문구 · 위치를 고칩니다.
2. 저장소 루트에서 처음 한 번만 설치합니다.

   ```bash
   npm i -D playwright
   npx playwright install chromium
   ```

3. 이미지를 다시 만듭니다. `docs/readme/` 의 PNG를 덮어씁니다.

   ```bash
   node docs/readme/src/render.mjs
   ```
