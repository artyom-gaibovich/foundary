"""Подтверждённые в браузере условия поиска резюме работодателем."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(max_length=500, pattern=r"^[^\x00\r\n]*$")]
Code = Annotated[str, Field(pattern=r"^[0-9]{1,12}$")]
Experience = Literal["noExperience", "between1And3", "between3And6", "moreThan6"]
Period = Literal["", "all_time", "last_year", "last_three_years", "last_six_years"]


class ResumeSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: Text = ""
    extra: Text = ""
    exclude: Text = ""
    period_days: Literal[0, 1, 3, 7, 30, 365] = 30
    area: Code | Literal[""] = ""
    professional_role: Code | Literal[""] = ""
    profession_experience: str = Field("", pattern=r"^(?:[0-9]{1,12}(?:\.[a-z_0-9]{1,40})?)?$")
    filter_exp_industry: Code | Literal[""] = ""
    filter_exp_period: Period = ""
    pos: list[Literal["full_text", "position", "workplace_position", "workplace_description",
                      "workplace_organization", "workplaces", "education", "keywords"]] = Field(default_factory=list, max_length=8)
    logic: Literal["", "normal", "phrase", "any", "except"] = "normal"
    exp_period: Period = "all_time"
    exp_company_size: Literal["", "any", "small", "medium", "large"] = "any"
    experience: list[Experience] = Field(default_factory=list, max_length=4)
    work_format: list[Literal["ON_SITE", "REMOTE", "HYBRID", "FIELD_WORK", "FLY_IN_FLY_OUT"]] = Field(default_factory=list, max_length=5)
    employment_form: list[Literal["FULL", "PART_TIME", "INTERNSHIP", "VOLUNTEER"]] = Field(default_factory=list, max_length=4)
    job_search_status: list[Literal["unknown", "active_search", "looking_for_offers", "has_job_offer",
                                    "accepted_job_offer", "not_looking_for_job"]] = Field(default_factory=list, max_length=6)
    business_trip_readiness: list[Literal["ready", "never", "sometimes"]] = Field(default_factory=list, max_length=3)
    relocation: Literal["", "living_or_relocation", "living"] = ""
    salary_from: int | None = Field(None, ge=0, le=10**10)
    salary_to: int | None = Field(None, ge=0, le=10**10)
    currency_code: Literal["", "RUR", "RUB", "USD", "EUR"] = ""
    only_with_salary: bool = False
    skill: list[Code] = Field(default_factory=list, max_length=50)
    verified_skills: list[Code] = Field(default_factory=list, max_length=50)
    language: list[Annotated[str, Field(pattern=r"^[a-z]{3}\.[a-z0-9]{1,12}$")]] = Field(default_factory=list, max_length=20)
    education_level: list[Annotated[str, Field(pattern=r"^[a-zA-Z_]{1,40}$")]] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def check_range(self):
        if self.salary_from is not None and self.salary_to is not None and self.salary_from > self.salary_to:
            raise ValueError("Нижняя граница дохода больше верхней.")
        if "full_text" in self.pos and len(self.pos) > 1:
            raise ValueError("Выберите отдельные разделы или поиск по всему резюме.")
        return self
