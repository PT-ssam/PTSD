<p align="center">
  <img src="docs/readme/banner.png" alt="PTSD — Presentation Training Simulation & Debriefing. 제안 발표 질의응답, 심사장처럼 미리 연습합니다" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Vue_3-42b883?style=flat-square&logo=vuedotjs&logoColor=white" alt="Vue 3">
  <img src="https://img.shields.io/badge/Java_21-E76F00?style=flat-square&logo=openjdk&logoColor=white" alt="Java 21">
  <img src="https://img.shields.io/badge/Spring_WebFlux-6DB33F?style=flat-square&logo=spring&logoColor=white" alt="Spring WebFlux">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/LangGraph-1C3C3C?style=flat-square&logo=langchain&logoColor=white" alt="LangGraph">
  <img src="https://img.shields.io/badge/Celery-37814A?style=flat-square&logo=celery&logoColor=white" alt="Celery">
  <br>
  <img src="https://img.shields.io/badge/PostgreSQL_+_pgvector-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL + pgvector">
  <img src="https://img.shields.io/badge/Redis-DC382D?style=flat-square&logo=redis&logoColor=white" alt="Redis">
  <img src="https://img.shields.io/badge/Amazon_EKS-FF9900?style=flat-square&logo=amazoneks&logoColor=white" alt="Amazon EKS">
  <img src="https://img.shields.io/badge/OpenAI-412991?style=flat-square&logo=openai&logoColor=white" alt="OpenAI">
  <img src="https://img.shields.io/badge/Deepgram_STT-13EF93?style=flat-square&logoColor=black" alt="Deepgram STT">
  <img src="https://img.shields.io/badge/ElevenLabs_TTS-000000?style=flat-square&logo=elevenlabs&logoColor=white" alt="ElevenLabs TTS">
</p>

<p align="center">
  <b>제안서에 쓴 숫자와 판단 근거를 말로 설명해 보는 모의 심사입니다.</b><br>
  RFP와 제안서를 올리면 AI 심사위원이 자료에서 확인할 부분을 찾아 질문합니다.<br>
  마이크로 답변하고, 끝난 뒤에는 질문별 녹음과 피드백을 다시 볼 수 있습니다.
</p>

<p align="center">
  <a href="#왜-만들었나">왜 만들었나</a> ·
  <a href="#화면으로-보기">화면으로 보기</a> ·
  <a href="#코드-구성">코드 구성</a> ·
  <a href="#기술-선택과-결과">기술 선택과 결과</a> ·
  <a href="#만든-사람들">만든 사람들</a>
</p>

## 왜 만들었나

제안 발표의 질의응답을 연습하려면 자료를 미리 읽고 물어봐 줄 전문가가 필요합니다. 매번 섭외하고 일정을 맞추기 어렵고, 혼자서는 답변 뒤에 이어질 꼬리질문을 예상하기 힘듭니다.
PTSD는 제안서를 읽은 AI 심사위원과 목소리로 반복해서 연습하고, 답변마다 무엇이 부족했는지 확인하도록 만들었습니다.

## 화면으로 보기

### 1. 심사에 쓸 자료를 올립니다

- **RFP · 제안서**는 필수, **예상 Q&A · 참고자료**(발표 슬라이드 등)는 선택입니다.
- 올린 파일을 읽어 질문에 인용할 문서 근거를 준비합니다.
- 홈에서 준비 진행률과 문제가 생긴 파일을 확인합니다.

<p align="center"><img src="docs/readme/proposal-upload.gif" width="100%" alt="제안 이름과 발표 예정일을 입력하고 RFP, 제안서, 참고자료를 형식 그대로 올리는 시연"></p>

### 2. 위원을 고르고 목소리로 답변합니다

- 위원마다 분야가 다릅니다. 재무 위원은 비용 산정 근거를, 기술 위원은 요구사항 충족 방법을 묻습니다.
- **연습 모드**는 원하는 위원만, **실전 모드**는 구성한 위원 전원이 참여합니다.
- 답이 부족하면 **꼬리질문**, 답이 길어지면 **끼어들기**가 나옵니다. 회차는 일시정지했다가 이어갈 수 있습니다.

<p align="center"><img src="docs/readme/panel-selection.gif" width="100%" alt="RFP에 맞춰 추천된 위원 5명의 분야와 성향을 확인하고 장치 점검 후 시작하는 시연"></p>

<p align="center"><img src="docs/readme/voice-qna.gif" width="100%" alt="위원이 목소리로 묻고, 다른 위원이 이어서 묻고, 답이 길어지면 끊고 끼어드는 음성 질의응답 시연"></p>

### 3. 내 답변을 근거와 함께 다시 봅니다

- **정확성 · 논리성 · 설득력 · 대응태도** 점수와 질문별 피드백이 남습니다.
- 녹음을 다시 듣고, 빠진 수치나 설명을 모범 답안과 비교합니다.
- 판단 근거가 연결된 항목은 인용한 원문 문서까지 확인합니다.

<p align="center"><img src="docs/readme/question-feedback.gif" width="100%" alt="RFP 평가 항목별 점수, 질문별 피드백, 개선 답안과 원문 근거를 확인하는 시연"></p>

### 4. 회차 보고서로 한눈에 봅니다

- 회차 점수와 **잘한 점 · 고칠 점**, RFP 평가 항목별 · 심사위원별 결과를 봅니다.
- 답변 시간 · 꼬리질문 · 끼어들기로 **답변 습관**을 확인합니다.
- **다음 연습에서 집중할 곳**을 정리해 PDF로 저장하고, 회차별로 비교합니다.

<p align="center"><img src="docs/readme/round-report.gif" width="80%" alt="실제 회차 보고서를 첫 장의 점수부터 질문별 기록, 다음 연습에서 집중할 곳까지 내려 보는 모습"></p>

### 5. 현장 질문을 다음 제안에 반영합니다

실제 심사에서 받은 질문과 그때 한 답변을 **현장데이터**에 남기면, 분야에 맞는 위원에게 연결되어 다음 질문을 만들 때 참고됩니다.

<p align="center"><img src="docs/readme/field-data.gif" width="100%" alt="실제 발표에서 받은 질문과 분야, 그때 한 답변을 등록하고 분야에 맞는 위원에게 연결하는 시연"></p>

## 코드 구성

<p align="center"><img src="docs/readme/architecture.png" alt="브라우저, Amazon EKS의 프론트엔드·백엔드·AI API·Redis·Celery 워커, RDS·S3·EFS, 외부 AI API, 팀 GPU 서버의 연결과 배포 흐름을 그린 서버 아키텍처" width="100%"></p>

- **문서 처리:** 파일마다 **파싱 → 임베딩 → DB 적재**를 따로 진행합니다. 작은 RFP가 먼저 끝나면 다른 파일을 기다리지 않고 임베딩을 시작합니다. 자료가 준비되면 위원 구성과 질문을 만들고, 질문까지 준비된 제안부터 심사를 시작할 수 있습니다.
- **음성 회차:** 브라우저 → 백엔드 → AI 서버를 WebSocket으로 잇습니다. 위원의 질문을 듣고 답하면, 다음 질문이나 꼬리질문이 이어집니다.

직접 실행하려면 [로컬 실행 안내](tools/local/README.md)를 보세요.

## 기술 선택과 결과

답변이 끝나고 다음 질문이 나올 때까지 2초. 처음에 잡은 목표입니다. 여기에 맞는 조합을 찾으려고 음성 인식, 발화 종료 판단, 음성 합성, 검색을 하나씩 떼어 비교했습니다.

| 영역 | 비교한 것 | 선택 |
| --- | --- | --- |
| 음성 인식 | Whisper 계열, SenseVoice, Zipformer, GPT Transcribe, Nova-3 | Deepgram Nova-3 스트리밍 + 문서 용어 사전 |
| 발화 종료 | Namo, Smart Turn, LiveKit, Laya | Silero VAD + Namo Korean, 대체 Smart Turn |
| 음성 합성 | 음성팩 11종 조사, 2종 실측 | ElevenLabs, 대체 OpenAI TTS |
| 임베딩 | BGE-M3 dense · hybrid, OpenAI 3-large | BGE-M3 dense |
| 청킹 | 문단, 600자 · 1,200자 묶음, 시맨틱 2종 | 시맨틱 100~400자 |

### 느린 건 LLM이 아니라 음성이었습니다

STT → 검색 → 질문 생성 → TTS를 차례로 부르는 첫 PoC는 다음 질문까지 평균 7.83초가 걸렸습니다. 나눠 재 보니 검색과 질문 생성은 1.93초였고, 나머지 5.90초(75%)가 STT와 TTS였습니다. 그래서 프롬프트보다 음성 구간을 먼저 손봤습니다.

### STT: 답변이 길어져도 기다리지 않게

처음 고른 Whisper-small은 2.4초마다 누적된 음성을 다시 전사하는 방식이라, 답변이 길수록 끝난 뒤의 대기가 늘었습니다. 말하는 동안 전사를 끝내는 Nova-3 스트리밍으로 바꾸고, 같은 녹음 24개로 비교했습니다.

| 답변 길이 | 전사 지연<br>Whisper-small → Nova-3 | 전문용어 일치율<br>Whisper-small → Nova-3 |
| --- | --- | --- |
| 10~16초 (16개) | 4.24초 → **0.25초** | 73.5% → 61.8% |
| 약 2분 (6개) | 36.81초 → **0.19초** | 57.1% → **74.3%** |
| 약 5분 (2개) | 127.31초 → **0.20초** | 50.0% → **86.4%** |

Nova-3에는 RFP와 제안서에서 뽑은 용어를 힌트(Keyterm)로 함께 넘깁니다. 설정만 바꿔 따로 비교했을 때 힌트를 켜자 일치율이 짧은 답변은 52.9%에서 70.6%로, 5분 답변은 59.1%에서 86.4%로 올랐습니다. 일반어까지 넣어 사전을 77개로 늘려도 봤지만 긴 답변에서 오히려 떨어져, 문서 용어 49개만 쓴 구성을 택했습니다. 짧은 답변의 전문용어는 여전히 Whisper-small이 나아서 남은 과제입니다.

### 말이 끝났는지는 글과 소리로 나눠 판단

무음만 보면 생각하느라 멈춘 사이에 다음 질문이 나올 수 있습니다. 그래서 무음은 Silero VAD로 잡고, 정말 끝난 말인지는 따로 판단합니다. 전사문을 읽는 Namo Korean은 평균 0.08초, 소리를 듣는 Smart Turn은 1.59초가 걸려 Namo를 먼저 쓰고 Smart Turn을 대체로 두었습니다.

### TTS: 위원마다 다른 목소리, 바로 나오는 첫마디

위원을 구분하려면 한국어 목소리가 남녀 5개 이상씩 있어야 하고, 성향에 맞춰 말투도 바뀌어야 했습니다. 11종 가운데 조건에 맞고 비교 자료를 갖춘 ElevenLabs와 Gemini에 같은 질문 10개를 읽혔습니다. 시작 지연 중앙값은 ElevenLabs 0.24초, Gemini 2.86초였습니다.

### 검색: 점수가 비슷하면 단순한 쪽

제안서 청크 2,574개에 한국어 · 영어 질의 219개를 던져 정답 페이지를 찾는지 봤습니다.

| 구성 | R@5 | MRR@10 | 판단 |
| --- | --- | --- | --- |
| **BGE-M3 dense** | 98% | 0.939 | 채택. 벡터 검색 한 번으로 끝남 |
| BGE-M3 dense + sparse | 99% | 0.956 | 조금 높지만 저장 · 검색 경로가 하나씩 더 필요 |
| OpenAI 3-large | 98% | 0.914 | 문서와 질의를 임베딩할 때마다 호출료 발생 |

### 237쪽 RFP가 알려 준 것

실제 공공 RFP를 올리자 분석이 실패했습니다. 문단마다 청크를 만들어 4,567개가 됐고, 임베딩 결과 파일이 101MB로 백엔드 한도 64MB를 넘었습니다. 급한 대로 1,200자씩 묶어 통과시켰는데, 검색 품질을 재 보니 MRR이 0.63에서 0.47로 떨어져 있었습니다.

되돌리고 원인부터 고쳤습니다. 결과를 500개 단위로 나눠 보내 크기 제한을 없앤 다음, 청크 크기는 검색 품질만 보고 다시 정했습니다.

| 청크 방식 | 청크 수 | Recall@8 | MRR |
| --- | --- | --- | --- |
| 문단 단위 (처음) | 4,567 | 0.76 | 0.63 |
| 1,200자 묶음 (임시 대응) | 495 | 0.70 | 0.47 |
| **시맨틱 100~400자 (채택)** | 1,532 | 0.76 | 0.60 |

같은 문서에서 PDF 파서의 최대 메모리도 1,275MB에서 416MB로 줄었습니다. 파서가 컨테이너 할당량이 아니라 노드의 CPU 수를 보고 프로세스를 여러 개 띄우던 문제였습니다.

### 위원 5명의 질문을 한꺼번에

위원별 질문은 서로 기다릴 이유가 없는데도 한 명씩 만들고 있었습니다. 동시에 돌리도록 바꾸자 한 프로젝트에서 8.5분 걸리던 작업이 1분 42초로 줄었습니다.

<sub>개발 중 각기 다른 환경에서 잰 값입니다. 지연은 중앙값(PoC와 발화 종료는 평균)이고, STT는 모델과 실행 방식을 함께 바꾼 비교입니다. 발화 종료는 끝까지 말한 답변 24개로만 시험했고, 청킹 평가는 질문 50개를 썼습니다. 2초 목표는 전체 구간으로 검증하지 못했습니다.</sub>

## 만든 사람들

**SKALA U1-6 · 팀 PT쌤**

| <img src="https://github.com/ReZend-BaBo.png" width="96"> | <img src="https://github.com/kimhansol-0427.png" width="96"> | <img src="https://github.com/jun394647.png" width="96"> | <img src="https://github.com/www-jong.png" width="96"> | <img src="https://github.com/jun-yeong1.png" width="96"> |
| :---: | :---: | :---: | :---: | :---: |
| **이성환** | **김한솔** | **박준형** | **원종현** | **이준영** |
| PM | Frontend | AI | Backend | Infra |
| [@ReZend-BaBo](https://github.com/ReZend-BaBo) | [@kimhansol-0427](https://github.com/kimhansol-0427) | [@jun394647](https://github.com/jun394647) | [@www-jong](https://github.com/www-jong) | [@jun-yeong1](https://github.com/jun-yeong1) |
