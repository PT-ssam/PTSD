// 실행 방식
//   LIVE  : 백엔드(/api)와 연결해서 동작 (npm run dev, npm run build 기본)
//   목업  : 브라우저(localStorage)만으로 동작하는 시안. 공유용 한 파일 html(build:single)과 npm run dev:mock
export const LIVE = !import.meta.env?.VITE_SINGLE && import.meta.env?.VITE_MOCK !== '1'
