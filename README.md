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

후보를 직접 돌려 보고 골랐습니다.

| 영역 | 선택 | 비교 대상 | 결과 |
| --- | --- | --- | --- |
| STT | **Deepgram Nova-3** 스트리밍 | Whisper-small | 2분 답변 전사 지연 36.8초 → **0.19초** |
| TTS | **ElevenLabs** | Gemini | 음성 시작 지연 2.86초 → **0.24초** |
| 발화 종료 | **Namo Korean** | Smart Turn | 판단 시간 1.59초 → **0.08초** |
| 임베딩 | **BGE-M3** 자체 운영 | OpenAI 3-large | R@5 98% 동률, MRR 0.914 → **0.939** |

**개발하면서 해결한 문제**

- **237쪽 RFP 분석 실패:** 101MB짜리 임베딩 결과를 나눠 전송하고, 시맨틱 청킹으로 검색 품질을 지키면서 청크를 4,567개에서 1,532개로 줄였습니다.
- **느린 질문 생성:** 위원별 순차 처리를 병렬로 바꿔 8.5분에서 1분 42초로 줄였습니다.
- **PDF 파서 메모리:** 컨테이너 CPU 할당량에 맞춰 프로세스 수를 정해 1,275MB에서 416MB로 줄였습니다.

<sub>개발 중 측정한 값이며, STT는 실행 방식까지 함께 바꾼 비교입니다.</sub>

## 만든 사람들

**SKALA U1-6 · 팀 PT쌤**

| <img src="https://github.com/ReZend-BaBo.png" width="96"> | <img src="https://github.com/kimhansol-0427.png" width="96"> | <img src="https://github.com/jun394647.png" width="96"> | <img src="https://github.com/www-jong.png" width="96"> | <img src="https://github.com/jun-yeong1.png" width="96"> |
| :---: | :---: | :---: | :---: | :---: |
| **이성환** | **김한솔** | **박준형** | **원종현** | **이준영** |
| PM | Frontend | AI | Backend | Infra |
| [@ReZend-BaBo](https://github.com/ReZend-BaBo) | [@kimhansol-0427](https://github.com/kimhansol-0427) | [@jun394647](https://github.com/jun394647) | [@www-jong](https://github.com/www-jong) | [@jun-yeong1](https://github.com/jun-yeong1) |
