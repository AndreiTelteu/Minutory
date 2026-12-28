<?php

namespace App\Http\Requests\Worker;

use Closure;
use DateTimeImmutable;
use DateTimeZone;
use Illuminate\Contracts\Validation\Validator;
use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Http\Exceptions\HttpResponseException;

abstract class WorkerFormRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    protected function offsetDatetimeRule(): Closure
    {
        return function (string $attribute, mixed $value, Closure $fail): void {
            if (! is_string($value)
                || preg_match('/^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:Z|[+-]\\d{2}:\\d{2})$/', $value) !== 1) {
                $fail('The meeting at field must be an offset-bearing ISO-8601 datetime.');

                return;
            }

            $parts = date_parse($value);
            if ($parts['error_count'] > 0 || $parts['warning_count'] > 0) {
                $fail('The meeting at field must be a valid datetime.');

                return;
            }

            $utcYear = (int) (new DateTimeImmutable($value))->setTimezone(new DateTimeZone('UTC'))->format('Y');
            if ($utcYear < 1000 || $utcYear > 9999) {
                $fail('The meeting at field must be between the years 1000 and 9999 in UTC.');
            }
        };
    }

    protected function failedValidation(Validator $validator): never
    {
        throw new HttpResponseException(response()->json([
            'error' => [
                'code' => 'validation_failed',
                'message' => 'The request data is invalid.',
                'details' => $validator->errors(),
            ],
        ], 422));
    }
}
