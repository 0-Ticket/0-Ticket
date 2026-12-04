# 재생 MCP 서버 샘플(#414)

손으로 만든 샘플이다. 실제 AWS에서 받은 것이 아니다. 계정 ID는 `111122223333`, IP는 문서용 대역, 이름은 가짜다.
형식은 `{"format": "soc-aws-replay/1", "responses": [{"service", "operation", "region"(선택), "params"(선택), "response"}]}`이다.
`region`이 없으면 서버의 기본 리전과 맞춘다. `replay_`로 시작하는 파일은 형식 검사 테스트용이다.
