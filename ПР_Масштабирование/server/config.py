"""Готовый модуль: настройки всех сервисов «Бортового журнала». Менять его не нужно.

Настройки читаются из переменных окружения, а если переменной нет – из файла .env (образец – .env.example).
Так один и тот же код работает и на компьютере ученика (адреса 127.0.0.1:8001…8004 из .env), и в контейнере
Docker: файла .env в образе нет, настройки передаются при запуске (docker run --env-file .env.docker или -e).

    from config import settings
    settings.trips_url          # "http://127.0.0.1:8001"
"""

import pathlib

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = pathlib.Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = Field(default="", description="Строка подключения к рабочей базе zhurnal; "
                              "шлюзу не нужна, сервисам с данными обязательна")
    test_database_url: str = Field(default="", description="Строка подключения к тестовой базе zhurnal_test")
    model_path: pathlib.Path = Field(default=BASE_DIR / "model" / "sign_cnn.pt", description="Файл модели; "
                                     "в контейнере он лежит на томе /models, путь записан в vision/Dockerfile")
    model_backend: str = Field(default="torch", description="Кто считает сеть: torch (файл .pt) или onnx "
                               "(файл .onnx, Т4.Б2.1)")
    model_load_delay: float = Field(default=0.0, ge=0, description="Искусственная задержка загрузки модели, с: "
                                    "так ведет себя большая модель (Т3.Б1.4, З5)")
    model_threads: int = Field(default=0, ge=0, description="Число потоков модели; 0 – выбрать по числу "
                               "процессоров, доступных контейнеру (Т3.Б1.4, повышенная сложность)")

    model_call_delay_ms: float = Field(default=0.0, ge=0, description="Искусственная постоянная цена одного вызова "
                                       "модели, мс: так ведет себя видеокарта или модель на другом компьютере. "
                                       "Вызовы идут по одному, размер пакета на цену не влияет (Т4.Б2.2)")
    batch_size: int = Field(default=1, ge=1, le=256, description="Пакетирование на лету: наибольший пакет снимков; "
                            "1 – выключено (Т4.Б2.2)")
    batch_wait_ms: float = Field(default=5.0, ge=0, description="Сколько первый снимок пакета ждет остальных, мс "
                                 "(Т4.Б2.2)")
    batch_adaptive: bool = Field(default=False, description="Подбирать ожидание под нагрузку: BATCH_WAIT_MS тогда – "
                                 "предел (Т4.Б2.2, повышенная сложность)")

    debug_hang: bool = Field(default=False, description="Открыть адрес POST /debug/hang: копия vision зависает по "
                             "просьбе (Т4.Б2.3). Только для проверочного стенда")

    db_pool_min: int = Field(default=2, ge=1, description="Пул соединений с базой: сколько соединений "
                             "держать открытыми всегда (Т3.Б2.2, З3)")
    db_pool_max: int = Field(default=10, ge=1, description="Пул соединений с базой: больше этого числа "
                             "соединений сервис не открывает; остальные запросы ждут свободного (Т3.Б2.2, З3)")

    redis_url: str = Field(default="redis://127.0.0.1:6379/0", description="Адрес Redis (Т3.Б2.3); "
                           "с Т3.Б2.5 – еще и поток событий events:trips")
    celery_broker_url: str = Field(default="redis://127.0.0.1:6379/0", description="Брокер Celery: "
                                   "очередь задач, база Redis 0 (Т3.Б2.4)")
    celery_result_backend: str = Field(default="redis://127.0.0.1:6379/1", description="Хранилище результатов "
                                       "задач Celery, база Redis 1 (Т3.Б2.4)")
    test_redis_url: str = Field(default="", description="Адрес Redis для тестов; если не задан, тесты "
                                "поднимают свой Redis в Docker")
    task_delay: float = Field(default=0.0, ge=0, description="Воркер: искусственная задержка на каждый снимок, с. "
                              "Так работала бы большая модель на снимке в полном размере (Т3.Б2.3, З4)")
    task_soft_limit: float = Field(default=30.0, gt=0, description="Мягкое ограничение времени задачи "
                                   "распознавания, с: в задаче возникает SoftTimeLimitExceeded (Т3.Б2.4, З4)")
    task_hard_limit: float = Field(default=60.0, gt=0, description="Жесткое ограничение времени, с: процесс "
                                   "воркера, выполняющий задачу, завершается принудительно (Т3.Б2.4, З4)")
    retry_delay: float = Field(default=1.0, gt=0, description="Повторы задачи отчета: первая задержка, с; "
                               "каждая следующая вдвое больше (Т3.Б2.4, З3)")
    batch_keep_hours: float = Field(default=24.0, gt=0, description="Сколько часов хранится пакет снимков: "
                                    "старые пакеты удаляет периодическая задача (Т3.Б2.4, З6)")

    consume_events: bool = Field(default=True, description="Читать поток событий в фоновом потоке сервиса "
                                 "(reports, notifications); тесты выключают и запускают потребителя сами (Т3.Б2.5)")
    consumer_name: str = Field(default="", description="Имя потребителя в группе; пусто – имя компьютера "
                               "(в контейнере его задает Docker, Т3.Б2.5)")
    events_claim_idle: float = Field(default=30.0, gt=0, description="Через сколько секунд без подтверждения "
                                     "событие другого потребителя считается брошенным и забирается (Т3.Б2.5, З4)")
    events_retry_every: float = Field(default=5.0, gt=0, description="Как часто, с, потребитель повторяет свои "
                                      "необработанные события и ищет брошенные чужие (Т3.Б2.5, З4)")
    outbox_interval: float = Field(default=0.5, gt=0, description="Повышенная сложность Т3.Б2.5: как часто, с, "
                                   "фоновый перенос проверяет исходящий ящик trips.outbox")

    trips_url: str = Field(default="http://127.0.0.1:8001", description="Адрес сервиса поездок")
    vision_url: str = Field(default="http://127.0.0.1:8002", description="Адрес сервиса распознавания")
    reports_url: str = Field(default="http://127.0.0.1:8003", description="Адрес сервиса отчетов")
    notifications_url: str = Field(default="http://127.0.0.1:8004", description="Адрес сервиса уведомлений (Т3.Б2.5)")
    request_timeout: float = Field(default=5.0, gt=0, description="Тайм-аут ответа сервиса для шлюза, с")
    log_level: str = Field(default="INFO", description="Подробность журнала: DEBUG, INFO, WARNING")
    log_sample: float = Field(default=1.0, ge=0, le=1, description="Доля успешных запросов, о которых остается запись "
                              "в журнале доступа; ошибки записываются всегда (Т4.Б1.3, повышенная сложность)")
    otlp_endpoint: str = Field(default="", description="Куда отправлять участки трасс, например http://jaeger:4318; "
                               "пусто – никуда (Т4.Б1.5)")
    trace_sample: float = Field(default=1.0, ge=0, le=1, description="Какая доля трасс сохраняется (Т4.Б1.5)")
    stand: str = Field(default="dev", description="Имя стенда в трассах: zhurnal_prod или zhurnal_proverka (Т4.Б1.5)")
    service_name: str = Field(default="worker", description="Имя процесса Celery в журнале: worker или beat; "
                              "у сервисов FastAPI имя задает create_app (Т4.Б1.3)")
    version: str = Field(default="dev", description="Номер коммита, из которого собран образ: переменную VERSION "
                         "записывает в образ docker build (Т4.Б1.2)")


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as error:
        missing = ", ".join(str(e["loc"][0]).upper() for e in error.errors())
        raise RuntimeError(f"Не заданы настройки {missing}. Скопируйте .env.example в .env "
                           "и впишите в строки подключения свой пароль.") from None


settings = load_settings()
