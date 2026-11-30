# 윈도우 PC에서 BGE-M3 임베딩 서버 띄우기

서버 파드의 메모리를 아끼려고 BGE-M3 임베딩만 윈도우 노트북(GPU)에서 돌리고, u1-6 서비스가 부른다.
LLM(Bedrock/OpenAI)과 받아쓰기(whisper)는 계속 서버에서 돈다. **인터넷에는 아무것도 열지 않는다.**

```
ptssam-web 파드 ─ web 컨테이너 ──HTTP 프록시 127.0.0.1:1056──▶ tailscale 사이드카(같은 파드)
                                                                │ WireGuard (내 tailnet)
                                                                ▼
                         노트북: tailscale serve https://<기기>.<tailnet>.ts.net ─▶ 127.0.0.1:8011 inference_service (BGE-M3, GPU)
```
- 접근: 내 tailnet 기기만(사이드카 포함). 그 위에 64자리 토큰(Bearer)을 한 번 더 확인한다.
- 토큰 없이 열리는 경로는 `/health/live` 하나뿐이다(`/docs`, `/openapi.json` 끔).

## 1. 노트북 준비 (한 번)
1. NVIDIA 드라이버 최신으로. PowerShell 에서 `nvidia-smi` 가 GPU를 보여야 한다.
2. Git, uv 설치: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
3. 저장소: `git clone https://github.com/<계정>/ai-presentation-qna-coach.git` → `git checkout feat/remote-embedding` (이미 받았으면 `git pull`)
4. `cd ai-presentation-qna-coach\poc-realtime-qna` 후
   `powershell -ExecutionPolicy Bypass -File tools\windows-embed\start-embed.ps1 -Setup`
   - 의존성, CUDA torch 를 깔고 `tools\windows-embed\.embed-token`(토큰)을 만든다. 이 파일은 커밋하지 않는다.
5. Tailscale 관리 콘솔 → DNS 에서 MagicDNS 와 HTTPS Certificates 가 켜져 있어야 한다(`tailscale serve` 의 https 주소에 필요).

## 2. 실행
`powershell -ExecutionPolicy Bypass -File tools\windows-embed\start-embed.ps1`
- Funnel 이 켜져 있었으면 끄고(`tailscale funnel reset`), `tailscale serve` 로 tailnet 안에만 연다.
- `https://<기기>.<tailnet>.ts.net` 주소가 출력되고 `Application startup complete` 가 뜨면 준비 완료.

## 3. 서버 파드를 tailnet 에 넣기 (한 번)
1. Tailscale 관리 콘솔 → Settings → Keys → **Generate auth key**
   - Reusable: 켬, Ephemeral: 켬(파드가 재시작되면 이전 노드가 자동으로 지워짐), 만료는 원하는 기간.
   - (권장) Tags 에 `tag:ptssam` 을 달고 아래 ACL 로 접근 범위를 노트북 8011 하나로 묶는다.
2. 맥 터미널(이 대화창 말고 별도 창)에서 키를 시크릿으로 넣는다. 키는 화면에 안 보인다.
   ```bash
   read -rs "TSKEY?Tailscale auth key: "; echo
   kubectl --context u1-6 -n u1-6 create secret generic ptssam-tailscale --from-literal=TS_AUTHKEY="$TSKEY"
   unset TSKEY
   ```
3. 서버 시크릿의 프록시 설정(키 이름만 바뀌고 값은 고정):
   ```bash
   kubectl --context u1-6 -n u1-6 patch secret ptssam-env --type merge -p '{"stringData":{"PTSSAM_EMBED_PROXY":"http://127.0.0.1:1056"}}'
   ```
   `PTSSAM_EMBED_URL`/`PTSSAM_EMBED_TOKEN` 은 그대로(주소가 Funnel 때와 같은 `https://<기기>.<tailnet>.ts.net`).

### 권장 ACL (Access controls)
```json
"tagOwners": { "tag:ptssam": ["autogroup:admin"] },
"grants": [
  { "src": ["tag:ptssam"], "dst": ["<노트북 기기 이름 또는 100.x IP>"], "ip": ["tcp:443"] }
]
```
기본 정책(모두 허용)을 그대로 쓰면 파드가 내 tailnet 의 다른 기기에도 닿을 수 있다. 서버가 뚫렸을 때를 대비해 위처럼 좁히는 것을 권장한다.

## 되돌리기
`PTSSAM_EMBED_URL` 을 지우고 `kubectl ... rollout restart deploy/ptssam-web` → 서버 안 BGE-M3 로 돌아간다. 사이드카는 남아 있어도 아무 일도 안 한다.

## 노트북 설정
- 전원 어댑터 연결, 절전·최대 절전 끄기, 덮개 닫을 때 "아무것도 안 함", 가능하면 유선 랜.
- Windows 업데이트 사용 시간 설정(자동 재시작 방지).

## 알아둘 것
- 노트북이 꺼지면 제안서 분석·유사 질문·보고서 근거 검색이 실패한다(서버 모델로 자동 전환하지 않음). 서버는 계속 뜬다. 짧은 끊김은 2번까지 다시 시도한다(`PTSSAM_EMBED_RETRIES`).
- 제안서·RFP 본문이 노트북으로 전송된다(tailnet 안 WireGuard 로 암호화).
- 기존 벡터와 호환: 모델·차원(BAAI/bge-m3, 1024)이 다르면 서버가 응답을 거부한다.
